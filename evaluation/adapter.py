"""Condition adapters (A1, A2, A3I-0, A4) for the fresh stateless 4-code environment.

Uses:
- evaluation/runner.py          (CaseInput, ConditionAdapter)
- evaluation/scoring.py         (ConditionPrediction, VIOLATION_CODES)
- evaluation/LLM_only_config.py (A3I0Config, A3I0_RESPONSE_SCHEMA, DEFAULT_A3I0_CONFIG)
- google-genai                  (Gemini client for A3I-0 and A4 fallback)
"""

from __future__ import annotations

import hashlib
import itertools
import json
import os
import random
import re
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, Sequence, TypeVar

from google import genai
from google.genai import errors, types

from evaluation.LLM_only_config import A3I0_RESPONSE_SCHEMA, A3I0Config, DEFAULT_A3I0_CONFIG
from evaluation.runner import CaseInput, ConditionAdapter, GeminiQuotaExhausted
from evaluation.scoring import ConditionName, ConditionPrediction, VIOLATION_CODES

ACTIVE_VIOLATION_SET = frozenset(VIOLATION_CODES)
A3I0_TOOL_NAME = "submit_booking_evaluation"
# The model's request_status -> prediction status (scored as needs_review_or_clarification)
A3I0_REQUEST_STATUSES = {
    "complete": "completed",
    "needs_clarification": "clarification",
    "needs_review": "needs_review",
}
_EPS = 1e-9


# ---------------------------------------------------------------------------
# Canonical plan ID, time parsing, hashing, timeout detection, and journaling
# ---------------------------------------------------------------------------


def make_plan_id(slots: Sequence[Mapping[str, Any]]) -> str:
    """Canonical deterministic plan ID shared across A1, A2, A3I-0, A4, and references."""
    return "|".join(sorted(str(s["slot_id"]) for s in slots))


def slot_sort_key(slot: Mapping[str, Any]) -> tuple[str, str, str, str]:
    """Protocol earliest-first ordering: start, vendor, package, slot ID."""
    return (
        str(slot.get("start", "")),
        str(slot.get("vendor_id", slot.get("vendor", ""))),
        str(slot.get("package_id", slot.get("package", ""))),
        str(slot.get("slot_id", "")),
    )


def _parse_minutes(ts: str, *, is_end: bool = False) -> float:
    """Parse an ISO-8601 timestamp or 'HH:MM' string into comparable minutes."""
    text = ts.strip()
    if "T" in text or " " in text:
        dt = datetime.fromisoformat(text)
        return dt.timestamp() / 60.0
    parts = text.split(":")
    if len(parts) < 2:
        raise ValueError(f"Unsupported timestamp format: {ts!r}")
    hours = int(parts[0])
    minutes = int(parts[1])
    seconds = float(parts[2]) if len(parts) > 2 else 0.0
    total = hours * 60.0 + minutes + seconds / 60.0
    if is_end and total == 0.0:
        return 1440.0
    return total

def _topological_service_order(
    services: Sequence[str],
    edges: Sequence[tuple[int, int]],
) -> list[str]:
    """Order services respecting directed index edges, breaking ties by listed position."""
    n = len(services)
    indegree = [0] * n
    adj: list[list[int]] = [[] for _ in range(n)]
    seen_edges: set[tuple[int, int]] = set()

    for u, v in edges:
        if 0 <= u < n and 0 <= v < n and u != v and (u, v) not in seen_edges:
            seen_edges.add((u, v))
            adj[u].append(v)
            indegree[v] += 1

    ready = [i for i in range(n) if indegree[i] == 0]
    topo: list[int] = []
    while ready:
        ready.sort()
        curr = ready.pop(0)
        topo.append(curr)
        for nxt in adj[curr]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)

    # Fallback to listed order if a cycle prevents full topological sorting
    if len(topo) != n:
        return list(services)
    return [services[i] for i in topo]


def _ordered_service_keys(
    bound_keys: Sequence[str],
    form_fields: Mapping[str, Any],
) -> list[str]:
    """Return A1's sequential greedy booking order without mutating form_fields."""
    norm_to_bound = {str(k).strip().lower(): k for k in bound_keys}
    services = [str(s).strip() for s in (form_fields.get("services") or ()) if str(s).strip()]

    preferred: list[str] = []

    raw_edges = form_fields.get("order_edges")
    raw_order = form_fields.get("order")

    if isinstance(raw_edges, (list, tuple)) and raw_edges and services:
        index_edges = [
            (int(edge[0]), int(edge[1]))
            for edge in raw_edges
            if isinstance(edge, (list, tuple)) and len(edge) == 2
        ]
        preferred.extend(_topological_service_order(services, index_edges))
    elif isinstance(raw_order, (list, tuple)) and raw_order:
        if all(isinstance(item, (list, tuple)) and len(item) == 2 for item in raw_order) and services:
            idx_by_norm = {s.lower(): i for i, s in enumerate(services)}
            pair_edges = [
                (idx_by_norm[str(a).strip().lower()], idx_by_norm[str(b).strip().lower()])
                for a, b in raw_order
                if str(a).strip().lower() in idx_by_norm and str(b).strip().lower() in idx_by_norm
            ]
            preferred.extend(_topological_service_order(services, pair_edges))
        else:
            preferred.extend(str(s).strip() for s in raw_order if str(s).strip())

    # Append any remaining listed services, then any remaining bound keys deterministically
    preferred.extend(services)

    ordered: list[str] = []
    seen: set[str] = set()
    for name in preferred:
        key = norm_to_bound.get(name.lower())
        if key is not None and key not in seen:
            seen.add(key)
            ordered.append(key)

    for key in sorted(bound_keys):
        if key not in seen:
            seen.add(key)
            ordered.append(key)

    return ordered


def _normalize_a1_form(form_fields: Mapping[str, Any]) -> dict[str, Any]:
    """Translate canonical_intent time_window to snapshot time without fabricating order fields."""
    normalized = dict(form_fields)
    if normalized.get("time") is None and isinstance(normalized.get("time_window"), Mapping):
        tw = normalized["time_window"]
        if tw.get("start_min") is not None and tw.get("end_min") is not None:
            s_min = int(tw["start_min"]) % 1440
            e_raw = int(tw["end_min"])
            e_min = 1440 if e_raw == 1440 else (e_raw % 1440)
            normalized["time"] = {
                "start": f"{s_min // 60:02d}:{s_min % 60:02d}",
                "end": "24:00" if e_min == 1440 else f"{e_min // 60:02d}:{e_min % 60:02d}",
            }
    return normalized

def _slice_travel_matrix(
    travel_matrix: Mapping[str, Mapping[str, Any]],
    involved_vendors: set[str],
) -> dict[str, dict[str, Any]]:
    """Restrict the TomTom matrix strictly to directed pairs between involved vendors."""
    sliced: dict[str, dict[str, Any]] = {}
    for from_vid in sorted(involved_vendors):
        row = travel_matrix.get(from_vid)
        if not isinstance(row, Mapping):
            continue
        inner = {
            to_vid: row[to_vid]
            for to_vid in sorted(involved_vendors)
            if to_vid != from_vid and to_vid in row
        }
        if inner:
            sliced[from_vid] = inner
    return sliced


def _sha256_json(payload: Mapping[str, Any]) -> str:
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _is_timeout_error(exc: Exception) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    name = type(exc).__name__.lower()
    if "timeout" in name or "deadline" in name:
        return True
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if code in (408, 504):
        return True
    msg = str(exc).lower()
    return "timed out" in msg or "deadline exceeded" in msg

TRANSIENT_HTTP_CODES = {429, 500, 502, 503, 504}


def _raise_if_quota_exhausted(exc: Exception, journal: "AttemptJournal", entry: Mapping[str, Any]) -> None:
    """A 429 left after retries stops the run (GeminiQuotaExhausted) instead of degrading."""
    if isinstance(exc, errors.APIError) and getattr(exc, "code", None) == 429:
        journal.record({**entry, "status": "quota_exhausted", "error": f"{type(exc).__name__}: {exc}"})
        raise GeminiQuotaExhausted(f"{entry.get('condition')} {entry.get('case_id')}: {exc}") from exc


class _TokenCountFailed(Exception):
    """count_tokens itself failed (network, timeout, non-quota API error), so the fit is unknown."""

    def __init__(self, status: str, reason: str) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason


MIN_GEMINI_DEADLINE_SECONDS = 10.0
_T = TypeVar("_T")

def _call_with_transient_retry(
    fn: Callable[[], _T],
    *,
    deadline_monotonic: float,
    max_transport_retries: int = 4,
    base_delay_seconds: float = 2.0,
    max_delay_seconds: float = 30.0,
    min_call_deadline_seconds: float = MIN_GEMINI_DEADLINE_SECONDS,
    on_retry: Callable[[int, errors.APIError, float], None] | None = None,
) -> tuple[_T, int]:
    """Retry transient Gemini API errors (429/5xx) with backoff inside the case deadline."""
    transport_retries = 0
    while True:
        try:
            return fn(), transport_retries
        except errors.APIError as exc:
            code = getattr(exc, "code", None)
            if code not in TRANSIENT_HTTP_CODES or transport_retries >= max_transport_retries:
                raise
            delay = min(base_delay_seconds * (2 ** transport_retries), max_delay_seconds)
            delay += random.uniform(0.0, 1.0)
            remaining = deadline_monotonic - time.monotonic()
            # Do not sleep and retry if less than 10s would remain for the next API call
            if remaining - delay < min_call_deadline_seconds:
                raise
            if on_retry is not None:
                on_retry(transport_retries + 1, exc, delay)
            time.sleep(delay)
            transport_retries += 1

# Process-wide pacer shared by the A4 fallback and A3I-0, so their generate_content calls stay
# under the free tier's 15 requests per minute (60 / 15 = 4.0 s, plus a margin)
_LAST_GENAI_CALL_AT = 0.0


def _pace_genai_call(min_interval_seconds: float = 4.2) -> None:
    global _LAST_GENAI_CALL_AT
    now = time.monotonic()
    wait = min_interval_seconds - (now - _LAST_GENAI_CALL_AT)
    if wait > 0:
        time.sleep(wait)
    _LAST_GENAI_CALL_AT = time.monotonic()


def _make_genai_client(api_key: str | None, timeout_seconds: float) -> genai.Client:
    """Create a google-genai client with HttpOptions timeout in milliseconds (>= 10s)."""
    key = api_key or os.environ.get("GEMINI_API_KEY")
    timeout_ms = int(max(MIN_GEMINI_DEADLINE_SECONDS, timeout_seconds) * 1000)
    return genai.Client(
        api_key=key,
        http_options=types.HttpOptions(timeout=timeout_ms),
    )


class AttemptJournal:
    """Append-only JSONL audit log for Gemini calls (A4 fallback and A3I-0)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, entry: Mapping[str, Any]) -> None:
        row = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            **entry,
        }
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, sort_keys=False) + "\n")


# ---------------------------------------------------------------------------
# Engine interface (port your engine/ modules behind this thin contract)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EngineRunResult:
    """Normalized output expected from engine.pipeline.parse_and_plan_snapshot."""

    # "completed" | "needs_review" | "clarification" | "outside_research_scope"
    status: str
    status_reason: str | None = None
    intent_candidate_mismatch: bool = False
    extracted_intent: Mapping[str, Any] | None = None
    selected_plan_id: str | None = None
    # Map plan_id -> frozenset of active violation codes (empty => feasible)
    plan_violations: Mapping[str, frozenset[str]] | None = None
    presented_plan_ids: frozenset[str] = frozenset()


class IARSEngine(Protocol):
    """Minimal contract between evaluation/adapter.py and engine/{parser,snapshot,scheduler}.py."""

    def engine_version_hash(self) -> str: ...

    def bind_candidates(
        self,
        intent: Mapping[str, Any],
        case_input: CaseInput,
    ) -> Mapping[str, Sequence[Mapping[str, Any]]] | None:
        """Bind an intent to case_input.candidate_slots (returns service -> ordered slots, or None on failure)."""
        ...

    def parse_and_plan_snapshot(
        self,
        case_input: CaseInput,
        *,
        fallback: Any | None = None,
    ) -> EngineRunResult:
        """Run grammar parse -> optional fallback -> review gate -> bind -> 4-code scheduler -> rank."""
        ...


# ---------------------------------------------------------------------------
# A1: Structured oracle form, sequential non-overlapping greedy (stateless)
# ---------------------------------------------------------------------------


class A1Adapter(ConditionAdapter):
    """Weak baseline: oracle form fields, same binding as A2/A4, sequential non-overlapping greedy."""

    condition: ConditionName = "A1"

    def __init__(
        self,
        engine: IARSEngine,
        *,
        config_id: str = "a1-form-sequential-greedy-stateless",
    ) -> None:
        self.engine = engine
        self.config_id = config_id

    def config_hash(self) -> str:
        payload = {
            "condition": self.condition,
            "config_id": self.config_id,
            "engine_hash": self.engine.engine_version_hash(),
            "selection_policy": "sequential_non_overlapping_greedy",
            "form_normalization": "time_window_to_hhmm_only",
            "service_order_policy": "topological_order_edges_then_listed",
            "max_slots_per_service": getattr(self.engine, "max_slots_per_service", None),
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True).encode("utf-8")
        ).hexdigest()

    def run_case(
        self,
        case_input: CaseInput,
        *,
        a1_form_fields: Mapping[str, Any] | None = None,
    ) -> ConditionPrediction:
        if a1_form_fields is None:
            return ConditionPrediction(
                case_id=case_input.case_id,
                condition=self.condition,
                config_id=self.config_id,
                status="no_form_representation",
                status_reason="unrepresentable_form_request",
                oracle_intent_used=True,
            )

        form = _normalize_a1_form(a1_form_fields)

        bound = self.engine.bind_candidates(form, case_input)  # <-- Pass form here
        if not bound:
            return ConditionPrediction(
                case_id=case_input.case_id,
                condition=self.condition,
                config_id=self.config_id,
                status="needs_review",
                status_reason="form_did_not_bind_to_candidates",
                oracle_intent_used=True,
            )

        service_order = _ordered_service_keys(list(bound.keys()), form)
        chosen_slots: list[Mapping[str, Any]] = []
        prev_end_min: float | None = None

        for service_name in service_order:
            pool = sorted(bound[service_name], key=slot_sort_key)
            if not pool:
                return ConditionPrediction(
                    case_id=case_input.case_id,
                    condition=self.condition,
                    config_id=self.config_id,
                    status="completed",
                    status_reason="service_has_no_candidate_slot",
                    oracle_intent_used=True,
                    extracted_intent=None,
                    selected_plan_id=None,
                    predicted_plan_violations=None,
                )

            picked: Mapping[str, Any] | None = None
            for slot in pool:
                start_min = _parse_minutes(str(slot["start"]), is_end=False)
                if prev_end_min is None or start_min + _EPS >= prev_end_min:
                    picked = slot
                    prev_end_min = _parse_minutes(str(slot["end"]), is_end=True)
                    break

            if picked is None:
                return ConditionPrediction(
                    case_id=case_input.case_id,
                    condition=self.condition,
                    config_id=self.config_id,
                    status="completed",
                    status_reason="no_non_overlapping_slot",
                    oracle_intent_used=True,
                    extracted_intent=None,
                    selected_plan_id=None,
                    predicted_plan_violations=None,
                )

            chosen_slots.append(picked)

        return ConditionPrediction(
            case_id=case_input.case_id,
            condition=self.condition,
            config_id=self.config_id,
            status="completed",
            oracle_intent_used=True,
            extracted_intent=None,
            selected_plan_id=make_plan_id(chosen_slots),
            predicted_plan_violations=None,
        )


# ---------------------------------------------------------------------------
# A4 Quote-grounded Gemini fallback client (graceful degradation on failure)
# ---------------------------------------------------------------------------


A4_FALLBACK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["proposals"],
    "properties": {
        "proposals": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["field", "value_json", "source_quote"],
                "properties": {
                    "field": {
                        "type": "string",
                        "enum": ["services", "date", "time", "order", "budget", "distance"],
                    },
                    "value_json": {
                        "type": "string",
                        "description": "JSON-encoded proposed canonical value for the unlocked field.",
                    },
                    "source_quote": {
                        "type": "string",
                        "description": "Exact verbatim substring from the customer request text justifying the proposal.",
                    },
                },
            },
        }
    },
}

A4_FALLBACK_SYSTEM_PROMPT = (
    "You resolve only unlocked or unresolved booking-intent fields from a customer request. "
    "Never overwrite locked facts, never make booking decisions, and do not guess values for "
    "genuinely ambiguous or vague phrases (return an empty proposals list when unsure). "
    "One exception: locked `services` may be incomplete. If the request clearly names another "
    "service the grammar missed (for example a misspelled service name), propose `services` "
    "listing the locked services plus the missed ones, quoting the words that name the missed "
    "service. Locked services are always kept. Do not add a service for wording that could mean "
    "more than one service. "
    "Every proposal MUST include `source_quote`, an exact verbatim substring from the customer "
    "request text, and must NOT quote words inside a shop name. "
    "Do NOT propose `order` from a plain list of services joined by \"and\" or \"also\"; only "
    "propose `order` when the quoted text explicitly states a sequence (e.g., \"before\", "
    "\"after\", \"then\", \"first\", \"followed by\", \"in that order\"). "
    "Use exact canonical JSON shapes for `value_json`: "
    "`services`: list of canonical names from [\"Hair\", \"Nail\", \"Facial\", \"Badminton\", \"Gym\", \"Swimming\"]; "
    "`date`: \"YYYY-MM-DD\"; "
    "`time`: {\"start\": \"HH:MM\", \"end\": \"HH:MM\"} (or one-sided {\"start\": \"HH:MM\"} / {\"end\": \"HH:MM\"}, 24-hour clock); "
    "`order`: list of two or more canonical service names in visit sequence; "
    "`budget`: non-negative number in RM; "
    "`distance`: non-negative number in km."
)

VALID_A4_FIELDS = frozenset({"services", "date", "time", "order", "budget", "distance"})

@dataclass(frozen=True)
class A4FallbackConfig:
    config_id: str = "a4-meaning-fallback-v2"
    model: str = "gemini-3.5-flash-lite"
    temperature: float = 0.0
    max_output_tokens: int = 2_048
    thinking_level: str = "MINIMAL"
    max_attempts: int = 2
    per_attempt_timeout_seconds: float = 20.0
    total_budget_seconds: float = 60.0
    max_transport_retries: int = 3
    transport_retry_base_delay_seconds: float = 2.0
    transport_retry_max_delay_seconds: float = 10.0

    def config_hash(self) -> str:
        return _sha256_json(
            {
                **asdict(self),
                "system_prompt": A4_FALLBACK_SYSTEM_PROMPT,
                "schema": A4_FALLBACK_SCHEMA,
                # Reject a proposal only when every occurrence of its quote overlaps a shop
                # name written in the request (not when the words appear in any catalogue name)
                "shop_quote_rule": "every_occurrence_overlaps_written_shop_name",
            }
        )


class GeminiMeaningFallback:
    """Selective quote-grounded fallback passed into engine.parse_and_plan_snapshot for A4.

    On timeout, provider failure, or invalid JSON after retry, logs the attempt to
    model_attempts.jsonl and returns None so A4 degrades gracefully to grammar-only.
    """

    def __init__(
        self,
        *,
        config: A4FallbackConfig = A4FallbackConfig(),
        journal: AttemptJournal,
        api_key: str | None = None,
    ) -> None:
        self.config = config
        self.journal = journal
        self.api_key = api_key

    def propose(
        self,
        *,
        case_id: str,
        request_text: str,
        scenario_clock_iso: str,
        locked_facts: Mapping[str, Any],
        unresolved_spans: Sequence[str],
        shop_names: Sequence[str],
    ) -> list[dict[str, Any]] | None:
        user_payload = json.dumps(
            {
                "request_text": request_text,
                "scenario_clock_iso": scenario_clock_iso,
                "locked_facts": dict(locked_facts),
                "unresolved_spans": list(unresolved_spans),
                "shop_names_forbidden_as_quotes": list(shop_names),
            },
            ensure_ascii=False,
        )

        gen_config = types.GenerateContentConfig(
            system_instruction=A4_FALLBACK_SYSTEM_PROMPT,
            temperature=self.config.temperature,
            max_output_tokens=self.config.max_output_tokens,
            response_mime_type="application/json",
            response_schema=A4_FALLBACK_SCHEMA,
            thinking_config=types.ThinkingConfig(
                thinking_level=self.config.thinking_level.upper(),
            ),
        )
        client = _make_genai_client(self.api_key, timeout_seconds=self.config.total_budget_seconds)
        case_deadline = time.monotonic() + self.config.total_budget_seconds
        last_error: str | None = None

        for attempt in range(1, self.config.max_attempts + 1):
            remaining = case_deadline - time.monotonic()
            if remaining < MIN_GEMINI_DEADLINE_SECONDS:
                self.journal.record(
                    {
                        "condition": "A4",
                        "case_id": case_id,
                        "phase": "meaning_fallback",
                        "attempt": attempt,
                        "status": "budget_exhausted",
                        "error": last_error or "less_than_10s_remaining_for_gemini_call",
                    }
                )
                return None

            prompt_text = (
                user_payload
                if attempt == 1
                else f"{user_payload}\n\nPrevious reply failed schema/quote validation ({last_error}). Return valid JSON only."
            )

            def _generate(prompt_text: str = prompt_text) -> Any:
                _pace_genai_call()
                remaining_now = case_deadline - time.monotonic()
                call_timeout = min(
                    self.config.per_attempt_timeout_seconds,
                    max(MIN_GEMINI_DEADLINE_SECONDS, remaining_now),
                )
                return client.models.generate_content(
                    model=self.config.model,
                    contents=prompt_text,
                    config=gen_config.model_copy(
                        update={"http_options": types.HttpOptions(timeout=int(call_timeout * 1000))}
                    ),
                )

            def _log_transient(retry_no: int, exc: errors.APIError, sleep_s: float, attempt: int = attempt) -> None:
                self.journal.record(
                    {
                        "condition": "A4",
                        "case_id": case_id,
                        "phase": "meaning_fallback",
                        "attempt": attempt,
                        "status": "transient_retry",
                        "transport_retry": retry_no,
                        "http_code": getattr(exc, "code", None),
                        "sleep_seconds": round(sleep_s, 3),
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )

            try:
                response, transport_retries = _call_with_transient_retry(
                    _generate,
                    deadline_monotonic=case_deadline,
                    max_transport_retries=self.config.max_transport_retries,
                    base_delay_seconds=self.config.transport_retry_base_delay_seconds,
                    max_delay_seconds=self.config.transport_retry_max_delay_seconds,
                    on_retry=_log_transient,
                )
                usage = getattr(response, "usage_metadata", None)
                usage_log = {
                    "prompt_tokens": getattr(usage, "prompt_token_count", None),
                    "output_tokens": getattr(usage, "candidates_token_count", None),
                    "thinking_tokens": getattr(usage, "thoughts_token_count", None),
                }
                raw_text = response.text or ""
                parsed = json.loads(raw_text)
                proposals, dropped_shop_quotes = self._validate_proposals(parsed, request_text, shop_names)
                self.journal.record(
                    {
                        "condition": "A4",
                        "case_id": case_id,
                        "phase": "meaning_fallback",
                        "attempt": attempt,
                        "status": "ok",
                        "proposal_count": len(proposals),
                        "dropped_shop_quote_count": dropped_shop_quotes,
                        "transport_retries": transport_retries,
                        "usage": usage_log,
                    }
                )
                return proposals
            except (AttributeError, TypeError, NameError):
                # Never swallow programming bugs as graceful fallback degradation
                raise
            except Exception as exc:
                _raise_if_quota_exhausted(exc, self.journal, {
                    "condition": "A4", "case_id": case_id, "phase": "meaning_fallback", "attempt": attempt})
                kind = (
                    "timeout"
                    if _is_timeout_error(exc)
                    else (
                        "validation_error"
                        if isinstance(exc, (ValueError, json.JSONDecodeError))
                        else "provider_error"
                    )
                )
                last_error = f"{type(exc).__name__}: {exc}"
                self.journal.record(
                    {
                        "condition": "A4",
                        "case_id": case_id,
                        "phase": "meaning_fallback",
                        "attempt": attempt,
                        "status": kind,
                        "error": last_error,
                    }
                )
                if kind == "provider_error":
                    return None

        return None

    @staticmethod
    def _shop_name_spans(request_text: str, shop_names: Sequence[str]) -> list[tuple[int, int]]:
        """Character spans where a catalogue shop name is written in the request text.

        Matched as whole words, ignoring case, like engine.parser's shop matching.
        """
        spans: list[tuple[int, int]] = []
        for shop in shop_names:
            if shop and shop.strip():
                pattern = re.compile(rf"\b{re.escape(shop.strip())}\b", re.I)
                spans.extend(m.span() for m in pattern.finditer(request_text))
        return spans

    @staticmethod
    def _quote_only_inside_shop_names(
        quote: str,
        request_text: str,
        shop_spans: Sequence[tuple[int, int]],
    ) -> bool:
        """True iff every occurrence of ``quote`` in the request overlaps a written shop name.

        A quote such as "gym" is grounded when the customer wrote it outside a shop name, even
        if a catalogue shop is called "Bukit Bintang Gym Hub".
        """
        start = request_text.find(quote)
        while start != -1:
            end = start + len(quote)
            if not any(start < s_end and s_start < end for s_start, s_end in shop_spans):
                return False
            start = request_text.find(quote, start + 1)
        return True

    @staticmethod
    def _validate_proposals(
        parsed: Any,
        request_text: str,
        shop_names: Sequence[str],
    ) -> tuple[list[dict[str, Any]], int]:
        """Return (validated proposals, number dropped because they quote only shop-name words)."""
        if not isinstance(parsed, dict) or not isinstance(parsed.get("proposals"), list):
            raise ValueError("Missing 'proposals' list")
        shop_spans = GeminiMeaningFallback._shop_name_spans(request_text, shop_names)
        validated: list[dict[str, Any]] = []
        dropped_shop_quotes = 0
        for item in parsed["proposals"]:
            if not isinstance(item, dict):
                raise ValueError("Proposal entry must be an object")
            field = item.get("field")
            if not isinstance(field, str) or field not in VALID_A4_FIELDS:
                raise ValueError(f"Invalid proposal field: {field!r}")
            raw_value_json = item.get("value_json")
            if not isinstance(raw_value_json, str):
                raise ValueError(f"Missing or non-string 'value_json' for field {field!r}")
            quote = str(item.get("source_quote", ""))
            if not quote or quote not in request_text:
                raise ValueError(f"Unverified source_quote: {quote!r}")
            if GeminiMeaningFallback._quote_only_inside_shop_names(quote, request_text, shop_spans):
                # Protocol rule: a proposal taken from words inside a shop name is rejected
                dropped_shop_quotes += 1
                continue
            validated.append(
                {
                    "field": field,
                    "value": json.loads(raw_value_json),
                    "source_quote": quote,
                }
            )
        return validated, dropped_shop_quotes

# ---------------------------------------------------------------------------
# A2 (grammar-only) and A4 (grammar + selective Gemini meaning fallback)
# ---------------------------------------------------------------------------


class _IARSProductAdapter(ConditionAdapter):
    """Shared adapter for A2 (fallback=None) and A4 (fallback=GeminiMeaningFallback)."""

    def __init__(
        self,
        *,
        condition: ConditionName,
        engine: IARSEngine,
        config_id: str,
        fallback: GeminiMeaningFallback | None,
    ) -> None:
        self.condition = condition
        self.engine = engine
        self.config_id = config_id
        self.fallback = fallback

    def config_hash(self) -> str:
        return _sha256_json(
            {
                "condition": self.condition,
                "config_id": self.config_id,
                "engine_hash": self.engine.engine_version_hash(),
                "fallback_hash": self.fallback.config.config_hash() if self.fallback else None,
                "violation_codes": list(VIOLATION_CODES),
            }
        )

    def run_case(
        self,
        case_input: CaseInput,
        *,
        a1_form_fields: Mapping[str, Any] | None = None,
    ) -> ConditionPrediction:
        result = self.engine.parse_and_plan_snapshot(case_input, fallback=self.fallback)

        if result.status in {"needs_review", "clarification", "outside_research_scope"}:
            return ConditionPrediction(
                case_id=case_input.case_id,
                condition=self.condition,
                config_id=self.config_id,
                status=result.status,
                status_reason=result.status_reason,
                extracted_intent=result.extracted_intent,
            )

        filtered_violations = (
            {pid: (codes & ACTIVE_VIOLATION_SET) for pid, codes in result.plan_violations.items()}
            if result.plan_violations is not None
            else None
        )
        return ConditionPrediction(
            case_id=case_input.case_id,
            condition=self.condition,
            config_id=self.config_id,
            status="completed",
            status_reason=result.status_reason,
            intent_candidate_mismatch=result.intent_candidate_mismatch,
            extracted_intent=result.extracted_intent,
            selected_plan_id=result.selected_plan_id,
            predicted_plan_violations=filtered_violations,
            presented_plan_ids=result.presented_plan_ids,
        )


class A2Adapter(_IARSProductAdapter):
    """Product grammar parser + deterministic 4-code scheduler, no LLM fallback."""

    def __init__(self, engine: IARSEngine, *, config_id: str = "a2-grammar-4code") -> None:
        super().__init__(condition="A2", engine=engine, config_id=config_id, fallback=None)


class A4Adapter(_IARSProductAdapter):
    """Product grammar parser + quote-grounded Gemini meaning fallback + 4-code scheduler."""

    def __init__(
        self,
        engine: IARSEngine,
        *,
        journal: AttemptJournal,
        fallback_config: A4FallbackConfig = A4FallbackConfig(),
        api_key: str | None = None,
        config_id: str = "a4-hybrid-4code",
    ) -> None:
        fallback = GeminiMeaningFallback(config=fallback_config, journal=journal, api_key=api_key)
        super().__init__(condition="A4", engine=engine, config_id=config_id, fallback=fallback)


# ---------------------------------------------------------------------------
# A3I-0: End-to-end Gemini (case-sliced TomTom matrix + 4 active violation codes)
# ---------------------------------------------------------------------------


class A3I0Adapter(ConditionAdapter):
    """LLM-only informed condition using forced function calling and strict validation."""

    condition: ConditionName = "A3I-0"

    def __init__(
        self,
        *,
        journal: AttemptJournal,
        config: A3I0Config = DEFAULT_A3I0_CONFIG,
        api_key: str | None = None,
    ) -> None:
        self.config = config
        self.config_id = config.config_id
        self.journal = journal
        self.api_key = api_key

    def config_hash(self) -> str:
        return _sha256_json(
            {
                "base_config_hash": self.config.config_hash(),
                "travel_matrix_scope": "involved_vendors_no_self_pairs",
            }
        )

    def run_case(
        self,
        case_input: CaseInput,
        *,
        a1_form_fields: Mapping[str, Any] | None = None,
    ) -> ConditionPrediction:
        # 1. Group candidate slots by service, sorted earliest-first (no date/time/shop filtering)
        pools: dict[str, list[Mapping[str, Any]]] = {}
        for slot in case_input.candidate_slots:
            svc = str(slot["service"])
            pools.setdefault(svc, []).append(slot)
        for svc in pools:
            pools[svc].sort(key=slot_sort_key)

        # A case with no candidate slots (e.g. a review or clarification case) is still sent to the
        # model with an empty plan list, so it can return its own request_status like A2/A4's gate

        # 2. Input token fit-check (drops latest slot from largest pool; ties -> earlier service)
        try:
            fit_result = self._fit_pools_to_token_budget(case_input, pools)
        except _TokenCountFailed as exc:
            return ConditionPrediction(
                case_id=case_input.case_id,
                condition=self.condition,
                config_id=self.config_id,
                status=exc.status,
                status_reason=exc.reason,
            )
        if fit_result is None:
            return ConditionPrediction(
                case_id=case_input.case_id,
                condition=self.condition,
                config_id=self.config_id,
                status="unavailable",
                status_reason="context_cannot_fit",
            )

        payload_text, index_to_plan_id, universe_status = fit_result
        presented_ids = frozenset(index_to_plan_id.values())

        # 3. Forced function call generation (max 2 attempts: 1 validation retry)
        tool = types.Tool(
            function_declarations=[
                types.FunctionDeclaration(
                    name=A3I0_TOOL_NAME,
                    description="Submit extracted intent, ranked feasible plan indices, and clashing plan violation codes.",
                    parameters=A3I0_RESPONSE_SCHEMA,
                )
            ]
        )
        gen_config = types.GenerateContentConfig(
            system_instruction=self.config.system_prompt,
            temperature=self.config.temperature,
            max_output_tokens=self.config.max_output_tokens,
            thinking_config=types.ThinkingConfig(thinking_level=self.config.thinking_level),
            tools=[tool],
            tool_config=types.ToolConfig(
                function_calling_config=types.FunctionCallingConfig(
                    mode=types.FunctionCallingConfigMode.ANY,
                    allowed_function_names=[A3I0_TOOL_NAME],
                )
            ),
        )

        client = _make_genai_client(self.api_key, timeout_seconds=self.config.deadline_seconds)
        last_validation_err: str | None = None
        # One deadline for the whole case: the validation retry and every transport retry share it
        case_deadline = time.monotonic() + self.config.deadline_seconds

        for attempt in range(1, self.config.max_attempts + 1):
            contents = (
                payload_text
                if attempt == 1
                else (
                    f"{payload_text}\n\n"
                    f"Your previous tool call failed strict schema validation ({last_validation_err}). "
                    "Re-emit the complete tool call with every plan index appearing exactly once."
                )
            )

            def _generate(contents: str = contents) -> Any:
                _pace_genai_call()
                # Each call may use only the time left before the case deadline, never under the 10s API floor
                remaining_s = max(MIN_GEMINI_DEADLINE_SECONDS, case_deadline - time.monotonic())
                return client.models.generate_content(
                    model=self.config.model,
                    contents=contents,
                    config=gen_config.model_copy(
                        update={"http_options": types.HttpOptions(timeout=int(remaining_s * 1000))}
                    ),
                )

            def _log_transient(retry_no: int, exc: errors.APIError, sleep_s: float, attempt: int = attempt) -> None:
                self.journal.record(
                    {
                        "condition": self.condition,
                        "case_id": case_input.case_id,
                        "phase": "generate",
                        "attempt": attempt,
                        "status": "transient_retry",
                        "transport_retry": retry_no,
                        "http_code": getattr(exc, "code", None),
                        "sleep_seconds": round(sleep_s, 3),
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )

            transport_retries = 0
            try:
                if case_deadline - time.monotonic() < MIN_GEMINI_DEADLINE_SECONDS:
                    raise TimeoutError("less than 10s left before case deadline")
                response, transport_retries = _call_with_transient_retry(
                    _generate,
                    deadline_monotonic=case_deadline,
                    max_transport_retries=self.config.max_transport_retries,
                    base_delay_seconds=self.config.transport_retry_base_delay_seconds,
                    max_delay_seconds=self.config.transport_retry_max_delay_seconds,
                    on_retry=_log_transient,
                )
            except Exception as exc:
                _raise_if_quota_exhausted(exc, self.journal, {
                    "condition": self.condition, "case_id": case_input.case_id, "phase": "generate",
                    "attempt": attempt})
                is_timeout = _is_timeout_error(exc)
                status = "timeout" if is_timeout else "unavailable"
                self.journal.record(
                    {
                        "condition": self.condition,
                        "case_id": case_input.case_id,
                        "phase": "generate",
                        "attempt": attempt,
                        "status": status,
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )
                return ConditionPrediction(
                    case_id=case_input.case_id,
                    condition=self.condition,
                    config_id=self.config_id,
                    status=status,
                    status_reason=f"{type(exc).__name__}: {exc}",
                    universe_status=universe_status,
                    presented_plan_ids=presented_ids,
                )

            usage = getattr(response, "usage_metadata", None)
            usage_log = {
                "prompt_tokens": getattr(usage, "prompt_token_count", None),
                "output_tokens": getattr(usage, "candidates_token_count", None),
                "thinking_tokens": getattr(usage, "thoughts_token_count", None),
            }

            try:
                args = self._extract_tool_args(response)
                pred = self._validate_and_build_prediction(
                    case_id=case_input.case_id,
                    args=args,
                    index_to_plan_id=index_to_plan_id,
                    universe_status=universe_status,
                )
                self.journal.record(
                    {
                        "condition": self.condition,
                        "case_id": case_input.case_id,
                        "phase": "generate",
                        "attempt": attempt,
                        "status": "ok",
                        "universe_status": universe_status,
                        "presented_plan_count": len(index_to_plan_id),
                        "transport_retries": transport_retries,
                        "usage": usage_log,
                    }
                )
                return pred
            except ValueError as exc:
                last_validation_err = str(exc)
                self.journal.record(
                    {
                        "condition": self.condition,
                        "case_id": case_input.case_id,
                        "phase": "generate",
                        "attempt": attempt,
                        "status": "schema_invalid",
                        "error": last_validation_err,
                        "transport_retries": transport_retries,
                        "usage": usage_log,
                    }
                )

        return ConditionPrediction(
            case_id=case_input.case_id,
            condition=self.condition,
            config_id=self.config_id,
            status="schema_invalid",
            status_reason=last_validation_err or "validation_failed_after_retry",
            universe_status=universe_status,
            presented_plan_ids=presented_ids,
        )

    def _fit_pools_to_token_budget(
        self,
        case_input: CaseInput,
        pools: dict[str, list[Mapping[str, Any]]],
    ) -> tuple[str, dict[int, str], str] | None:
        """Trim latest slot from largest pool until input fits token allowance.

        Returns None only when even one slot per pool does not fit; a failed count raises _TokenCountFailed.
        """
        working = {svc: list(slots) for svc, slots in pools.items()}
        ordered_services = sorted(working.keys())
        trimmed = False
        token_limit = (
            self.config.input_token_budget
            + self.config.prompt_overhead_allowance
            - self.config.reserved_fit_output_tokens
        )
        count_client = _make_genai_client(
            self.api_key,
            timeout_seconds=self.config.token_count_timeout_seconds,
        )

        while True:
            payload_text, index_to_plan_id = self._build_user_payload(
                case_input,
                working,
                ordered_services,
            )
            try:
                count_resp = count_client.models.count_tokens(
                    model=self.config.model,
                    contents=f"{self.config.system_prompt}\n\n{payload_text}",
                )
                total_tokens = int(count_resp.total_tokens)
            except Exception as exc:
                _raise_if_quota_exhausted(exc, self.journal, {
                    "condition": self.condition, "case_id": case_input.case_id, "phase": "count_tokens"})
                # A failed count is a technical failure, never "context_cannot_fit"
                status = "timeout" if _is_timeout_error(exc) else "unavailable"
                reason = f"count_tokens {type(exc).__name__}: {exc}"
                self.journal.record(
                    {
                        "condition": self.condition,
                        "case_id": case_input.case_id,
                        "phase": "count_tokens",
                        "status": status,
                        "error": reason,
                    }
                )
                raise _TokenCountFailed(status, reason) from exc

            if total_tokens <= token_limit:
                return payload_text, index_to_plan_id, ("universe_truncated" if trimmed else "full")

            # Find largest pool with >1 slot; ties go to earlier service
            trimmable = [svc for svc in ordered_services if len(working[svc]) > 1]
            if not trimmable:
                self.journal.record(
                    {
                        "condition": self.condition,
                        "case_id": case_input.case_id,
                        "phase": "count_tokens",
                        "status": "context_cannot_fit",
                        "total_tokens": total_tokens,
                        "token_limit": token_limit,
                    }
                )
                return None

            victim = max(trimmable, key=lambda svc: (len(working[svc]), -ordered_services.index(svc)))
            working[victim].pop()  # Drop latest slot
            trimmed = True

    @staticmethod
    def _build_user_payload(
        case_input: CaseInput,
        pools: Mapping[str, Sequence[Mapping[str, Any]]],
        ordered_services: Sequence[str],
    ) -> tuple[str, dict[int, str]]:
        # product() of no pools is one empty combination; no services means no plans
        combos = list(itertools.product(*(pools[svc] for svc in ordered_services))) if ordered_services else []
        numbered_plans: list[dict[str, Any]] = []
        index_to_plan_id: dict[int, str] = {}

        for idx, combo in enumerate(combos):
            pid = make_plan_id(combo)
            index_to_plan_id[idx] = pid
            numbered_plans.append(
                {
                    "plan_index": idx,
                    "slot_ids": [str(s["slot_id"]) for s in combo],
                }
            )

        involved_vendors = {
            str(s.get("vendor_id", s.get("vendor", "")))
            for svc in ordered_services
            for s in pools[svc]
            if s.get("vendor_id") or s.get("vendor")
        }
        vendor_hours = {
            vid: hrs
            for vid, hrs in case_input.vendor_opening_hours.items()
            if vid in involved_vendors
        }
        sliced_matrix = _slice_travel_matrix(case_input.travel_matrix, involved_vendors)

        payload = {
            "request_text": case_input.request_text,
            "scenario_clock_iso": case_input.scenario_clock_iso,
            "presented_slots": {svc: list(pools[svc]) for svc in ordered_services},
            "vendor_opening_hours": vendor_hours,
            "travel_matrix": sliced_matrix,
            "numbered_plans": numbered_plans,
        }
        return json.dumps(payload, ensure_ascii=False), index_to_plan_id

    @staticmethod
    def _extract_tool_args(response: Any) -> dict[str, Any]:
        calls = getattr(response, "function_calls", None) or []
        for fc in calls:
            if getattr(fc, "name", None) == A3I0_TOOL_NAME and isinstance(fc.args, Mapping):
                return dict(fc.args)
        raise ValueError(f"Expected forced function call '{A3I0_TOOL_NAME}', got none")

    def _validate_and_build_prediction(
        self,
        *,
        case_id: str,
        args: Mapping[str, Any],
        index_to_plan_id: Mapping[int, str],
        universe_status: str,
    ) -> ConditionPrediction:
        """Strictly validate A3I-0 tool arguments without repairing anything."""
        intent = args.get("intent")
        if not isinstance(intent, Mapping):
            raise ValueError("Missing or non-object 'intent'")

        # The model's own request status: a non-complete status stops the run before any plan is
        # used (the plan lists are not read), like the A2/A4 review gate
        request_status = args.get("request_status")
        if request_status not in A3I0_REQUEST_STATUSES:
            raise ValueError(f"'request_status' must be one of {sorted(A3I0_REQUEST_STATUSES)}, got {request_status!r}")
        if request_status != "complete":
            reason = str(args.get("status_reason") or "").strip() or "no_reason_given"
            return ConditionPrediction(
                case_id=case_id,
                condition=self.condition,
                config_id=self.config_id,
                status=A3I0_REQUEST_STATUSES[request_status],
                status_reason=f"model_{request_status}: {reason}",
                universe_status=universe_status,
                extracted_intent=dict(intent),
                presented_plan_ids=frozenset(index_to_plan_id.values()),
            )

        # Protocol: missing required intent value -> clarification
        services = intent.get("services")
        date = intent.get("date")
        if not services or not date:
            return ConditionPrediction(
                case_id=case_id,
                condition=self.condition,
                config_id=self.config_id,
                status="clarification",
                status_reason="missing_required_intent_field",
                universe_status=universe_status,
                extracted_intent=dict(intent),
                presented_plan_ids=frozenset(index_to_plan_id.values()),
            )

        feasible_indices = args.get("feasible_ranked_indices")
        clashing_plans = args.get("clashing_plans")
        if not isinstance(feasible_indices, list) or not isinstance(clashing_plans, list):
            raise ValueError("'feasible_ranked_indices' and 'clashing_plans' must be lists")

        expected_count = len(index_to_plan_id)
        seen: set[int] = set()
        predicted_violations: dict[str, frozenset[str]] = {}

        for raw_idx in feasible_indices:
            if not isinstance(raw_idx, int) or isinstance(raw_idx, bool):
                raise ValueError(f"Non-integer feasible index: {raw_idx!r}")
            if raw_idx not in index_to_plan_id:
                raise ValueError(f"Out-of-range feasible index: {raw_idx}")
            if raw_idx in seen:
                raise ValueError(f"Duplicate plan index: {raw_idx}")
            seen.add(raw_idx)
            predicted_violations[index_to_plan_id[raw_idx]] = frozenset()

        for entry in clashing_plans:
            if not isinstance(entry, Mapping):
                raise ValueError("Clashing plan entry must be an object")
            raw_idx = entry.get("plan_index")
            codes = entry.get("violations")
            if not isinstance(raw_idx, int) or isinstance(raw_idx, bool):
                raise ValueError(f"Non-integer clashing index: {raw_idx!r}")
            if raw_idx not in index_to_plan_id:
                raise ValueError(f"Out-of-range clashing index: {raw_idx}")
            if raw_idx in seen:
                raise ValueError(f"Duplicate plan index: {raw_idx}")
            if not isinstance(codes, list) or len(codes) == 0:
                raise ValueError(f"Clashing plan {raw_idx} must list at least one violation code")
            code_set = frozenset(str(c) for c in codes)
            invalid = code_set - ACTIVE_VIOLATION_SET
            if invalid:
                raise ValueError(f"Unknown violation code(s) for plan {raw_idx}: {sorted(invalid)}")
            seen.add(raw_idx)
            predicted_violations[index_to_plan_id[raw_idx]] = code_set

        if len(seen) != expected_count:
            missing = sorted(set(index_to_plan_id.keys()) - seen)
            raise ValueError(f"Missing {len(missing)} plan index(es), e.g. {missing[:5]}")

        selected_plan_id = index_to_plan_id[feasible_indices[0]] if feasible_indices else None

        return ConditionPrediction(
            case_id=case_id,
            condition=self.condition,
            config_id=self.config_id,
            status="completed",
            universe_status=universe_status,
            extracted_intent=dict(intent),
            selected_plan_id=selected_plan_id,
            predicted_plan_violations=predicted_violations,
            presented_plan_ids=frozenset(index_to_plan_id.values()),
        )
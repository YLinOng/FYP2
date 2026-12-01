"""Product IARS pipeline implementing IARSEngine on top of the grammar parser's ParseResult.

Field states come straight from engine.parser.ParseResult:
  - locked     : ``locked_fields``    (grammar evidence; immutable)
  - tentative  : ``tentative_fields`` (grammar saw the field but cannot settle it; blocks unless
                 the fallback resolves it)
  - unresolved : ``unresolved_spans`` (residual request text, passed to the fallback; it does
                 not block by itself)
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from engine.parser import RESEARCH_SERVICE_SYNONYMS, parse_request
from engine.scheduler import VIOLATION_CODES, schedule_plans
from engine.snapshot import bind_candidates as snapshot_bind_candidates
from evaluation.adapter import EngineRunResult, IARSEngine
from evaluation.runner import CaseInput

# Intent fields the fallback may propose (matches A4_FALLBACK_SCHEMA's field enum)
CANONICAL_INTENT_FIELDS: tuple[str, ...] = ("services", "date", "time", "order", "budget", "distance")

# A plan holds at most this many services; more needs clarification
MAX_SERVICES = 3

# An `order` proposal is accepted only when its source_quote states a sequence; a plain
# list of services joined by "and"/"also" is not an order
_ORDER_CUE_RE = re.compile(
    r"\b(before|after|afterwards|then|first|1st|second|2nd|third|3rd|last|followed|next|start with|finish with|end with|order|sequence)\b|->|=>|→",
    re.I,
)

# Engine sources whose exact text defines behaviour (vocabulary, binding, classification)
_ENGINE_SOURCES: tuple[str, ...] = ("parser.py", "snapshot.py", "scheduler.py", "pipeline.py")


def _normalize_fact(field: str, value: Any) -> Any:
    if value is None:
        return None
    if field == "services" and isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return frozenset(str(v).strip().lower() for v in value)
    if field == "order" and isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return tuple(str(v).strip().lower() for v in value)
    if field in ("budget", "distance"):
        try:
            return round(float(value), 6)
        except (TypeError, ValueError):
            return value
    if field == "time" and isinstance(value, Mapping):
        return tuple(sorted((str(k).strip().lower(), str(v).strip().lower()) for k, v in value.items()))
    return str(value).strip().lower() if isinstance(value, str) else value


_HHMM_RE = re.compile(r"^(?:(?:[01]\d|2[0-3]):[0-5]\d|24:00)$")


def _is_valid_field_value(field: str, value: Any) -> bool:
    """Validate canonical shape of a fallback proposal before accepting it."""
    if value is None:
        return False
    if field == "services":
        return isinstance(value, list) and bool(value) and all(isinstance(v, str) and v.strip() for v in value)
    if field == "date":
        if not isinstance(value, str) or len(value.strip()) != 10:
            return False
        try:
            date.fromisoformat(value.strip())
            return True
        except ValueError:
            return False
    if field == "time":
        # One-sided windows are valid ("after 1pm" -> {"start"}, "before 5pm" -> {"end"})
        return (
            isinstance(value, Mapping)
            and bool(value)
            and set(value.keys()) <= {"start", "end"}
            and all(isinstance(v, str) and bool(_HHMM_RE.match(v.strip())) for v in value.values())
        )
    if field == "order":
        return isinstance(value, list) and len(value) >= 2 and all(isinstance(v, str) and v.strip() for v in value)
    if field in ("budget", "distance"):
        return isinstance(value, (int, float)) and not isinstance(value, bool) and float(value) >= 0
    return False


_CANONICAL_SERVICES = {name.lower(): name for name in RESEARCH_SERVICE_SYNONYMS}


def _words(text: str) -> set[str]:
    return {w.lower() for w in re.findall(r"[A-Za-z0-9]+", text)}


def _extend_locked_services(
    locked_services: Sequence[str],
    value: Any,
    source_quote: str,
    unresolved_spans: Sequence[str],
) -> list[str] | None:
    """Locked services plus the ones a fallback proposal adds, or None when it adds none validly.

    The grammar locks every service it reads, but a service it could not read (a misspelling, a
    word outside the vocabulary) is left in the unresolved text. A proposal may add such a
    service when every added name is canonical and its quote contains an unresolved word, so
    the addition rests on text the grammar did not use. Locked services are always kept; the
    three-service cap is applied afterwards like any other service list.
    """
    if not isinstance(value, list) or not value or not all(isinstance(v, str) for v in value):
        return None
    proposed = [_CANONICAL_SERVICES.get(v.strip().lower()) for v in value]
    if None in proposed:
        return None
    have = {str(s).strip().lower() for s in locked_services}
    added = [s for s in dict.fromkeys(proposed) if s.lower() not in have]
    unresolved = set().union(*(_words(span) for span in unresolved_spans)) if unresolved_spans else set()
    if not added or not (_words(source_quote) & unresolved):
        return None
    return [*locked_services, *added]


def _is_locked_hard_blocked(
    locked: Mapping[str, Any],
    unsupported_conditions: Sequence[str],
    scenario_clock_iso: str,
) -> bool:
    """True when deterministic grammar facts already force a review/clarification stop."""
    if unsupported_conditions:
        return True
    if "services" in locked and isinstance(locked["services"], Sequence) and not isinstance(locked["services"], (str, bytes)):
        if len({str(s).strip().lower() for s in locked["services"]}) > MAX_SERVICES:
            return True
    if "date" in locked and locked["date"]:
        try:
            requested = date.fromisoformat(str(locked["date"])[:10])
        except ValueError:
            return True
        if requested < datetime.fromisoformat(scenario_clock_iso).date():
            return True
    return False


def _extract_vendor_kl_distances(shop_catalogue: Mapping[str, Any]) -> dict[str, float]:
    distances: dict[str, float] = {}
    vendors = shop_catalogue.get("vendors", shop_catalogue) if isinstance(shop_catalogue, Mapping) else {}
    if isinstance(vendors, Mapping):
        for vid, meta in vendors.items():
            if isinstance(meta, Mapping) and meta.get("distance_from_kl_km") is not None:
                distances[str(vid)] = float(meta["distance_from_kl_km"])
    elif isinstance(vendors, Sequence) and not isinstance(vendors, (str, bytes)):
        for meta in vendors:
            if isinstance(meta, Mapping) and meta.get("distance_from_kl_km") is not None:
                vid = str(meta.get("vendor_id", meta.get("id", "")))
                if vid:
                    distances[vid] = float(meta["distance_from_kl_km"])
    return distances


def _engine_source_hashes() -> dict[str, str]:
    root = Path(__file__).resolve().parent
    return {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in _ENGINE_SOURCES}


class StatelessIARSEngine(IARSEngine):
    """Concrete IARSEngine backing A1 (binding), A2 (grammar-only), and A4 (grammar + fallback)."""

    def __init__(
        self,
        *,
        max_slots_per_service: int | None = None,
        service_synonyms: Mapping[str, Sequence[str]] = RESEARCH_SERVICE_SYNONYMS,
        engine_tag: str = "iars-stateless-4code-v1",
    ) -> None:
        self.max_slots_per_service = max_slots_per_service
        self.service_synonyms = service_synonyms
        self.engine_tag = engine_tag

    def engine_version_hash(self) -> str:
        payload = {
            "engine_tag": self.engine_tag,
            "max_slots_per_service": self.max_slots_per_service,
            "violation_codes": list(VIOLATION_CODES),
            "services": {k: list(v) for k, v in sorted(self.service_synonyms.items())},
            "sources": _engine_source_hashes(),
        }
        blob = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(blob).hexdigest()

    def bind_candidates(
        self,
        intent: Mapping[str, Any],
        case_input: CaseInput,
    ) -> Mapping[str, Sequence[Mapping[str, Any]]] | None:
        return snapshot_bind_candidates(
            intent,
            case_input.candidate_slots,
            case_input.shop_catalogue,
            max_slots_per_service=self.max_slots_per_service,
        )

    def parse_and_plan_snapshot(
        self,
        case_input: CaseInput,
        *,
        fallback: Any | None = None,
    ) -> EngineRunResult:
        # Step 1: Grammar-first parse
        parsed = parse_request(
            case_input.request_text,
            case_input.scenario_clock_iso,
            case_input.shop_catalogue,
            service_synonyms=self.service_synonyms,
        )

        if parsed.outside_research_scope:
            return EngineRunResult(
                status="outside_research_scope",
                status_reason="service_outside_research_categories",
                extracted_intent=dict(parsed.intent),
            )

        intent: dict[str, Any] = dict(parsed.intent)
        locked: Mapping[str, Any] = parsed.locked_fields
        # Grammar-tentative fields block the search unless the fallback settles them
        pending_tentative: set[str] = set(parsed.tentative_fields)

        # Step 2: Selective quote-grounded Gemini fallback (A4 only)
        hard_blocked = _is_locked_hard_blocked(
            locked,
            parsed.unsupported_conditions,
            case_input.scenario_clock_iso,
        )
        if fallback is not None and parsed.needs_fallback and not hard_blocked:
            proposals = fallback.propose(
                case_id=case_input.case_id,
                request_text=case_input.request_text,
                scenario_clock_iso=case_input.scenario_clock_iso,
                locked_facts=dict(locked),
                unresolved_spans=list(parsed.unresolved_spans),
                shop_names=list(parsed.shop_names_catalogue),
            )
            # proposals is None on timeout/provider/validation error -> degrade cleanly to grammar-only
            for prop in proposals or ():
                field = str(prop["field"])
                value = prop["value"]
                if field not in CANONICAL_INTENT_FIELDS:
                    continue

                # Locked services are a floor: the fallback may add services the grammar missed
                if field == "services" and "services" in locked:
                    extended = _extend_locked_services(locked["services"], value, str(prop.get("source_quote", "")),
                                                       parsed.unresolved_spans)
                    if extended is not None:
                        intent["services"] = extended
                    continue

                # Other grammar-locked facts are immutable; ignore redundant or hallucinated LLM proposals
                if field in locked:
                    continue

                # Reject null or malformed proposal shapes before clearing a tentative gate
                if not _is_valid_field_value(field, value):
                    continue

                # An order needs a sequencing cue in its quote, not just a list of services
                if field == "order" and not _ORDER_CUE_RE.search(str(prop.get("source_quote", ""))):
                    continue

                intent[field] = value
                pending_tentative.discard(field)

        # Step 3: Review gate. Unsettled grammar-tentative fields, missing services/date and
        # unsupported conditions block the search. An unsettled tentative value (for example a
        # date whose stated weekday disagrees) is not used.
        blocking_tentative = sorted(pending_tentative)
        for field in blocking_tentative:
            if field not in locked:
                intent[field] = None
        has_services = bool(intent.get("services"))
        has_date = bool(intent.get("date"))

        # Service cap and past date (Malaysia date of the scenario clock); both need clarification
        if has_services and len({str(s).strip().lower() for s in intent["services"]}) > MAX_SERVICES:
            return EngineRunResult(
                status="clarification",
                status_reason=f"too_many_services:{len(intent['services'])}>{MAX_SERVICES}",
                extracted_intent=intent,
            )
        if has_date:
            try:
                requested = date.fromisoformat(str(intent["date"])[:10])
            except ValueError:
                return EngineRunResult(
                    status="clarification", status_reason="invalid_date", extracted_intent=intent)
            if requested < datetime.fromisoformat(case_input.scenario_clock_iso).date():
                return EngineRunResult(
                    status="clarification", status_reason="past_date", extracted_intent=intent)

        if not has_services or not has_date or blocking_tentative or parsed.unsupported_conditions:
            status = "needs_review" if (has_services and has_date) else "clarification"
            missing = [name for name, present in (("services", has_services), ("date", has_date))
                       if not present and name not in pending_tentative]
            reasons: list[str] = []
            if missing:
                reasons.append(f"missing:{','.join(missing)}")
            if blocking_tentative:
                reasons.append(f"tentative:{','.join(blocking_tentative)}")
            if parsed.unsupported_conditions:
                reasons.append(f"unsupported:{','.join(parsed.unsupported_conditions)}")
            return EngineRunResult(
                status=status,
                status_reason=";".join(reasons) or status,
                extracted_intent=intent,
            )

        # Step 4: Bind candidates (exact service-set mismatch is an incorrect completed decision)
        bound = self.bind_candidates(intent, case_input)
        if bound is None:
            return EngineRunResult(
                status="completed",
                status_reason="intent_candidate_mismatch",
                intent_candidate_mismatch=True,
                extracted_intent=intent,
                selected_plan_id=None,
                plan_violations={},
                presented_plan_ids=frozenset(),
            )

        # Step 5 & 6: Classify every plan (4 active codes, TomTom matrix) and rank feasible plans
        vendor_kl_distances = _extract_vendor_kl_distances(case_input.shop_catalogue)
        sched = schedule_plans(
            bound,
            intent,
            case_input.travel_matrix,
            vendor_kl_distances=vendor_kl_distances,
        )

        return EngineRunResult(
            status="completed",
            extracted_intent=intent,
            selected_plan_id=sched.selected_plan_id,
            plan_violations=sched.plan_violations,
            presented_plan_ids=sched.presented_plan_ids,
        )

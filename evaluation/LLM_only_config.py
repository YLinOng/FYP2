"""Frozen A3I-0 configuration for stateless 4-violation evaluation."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any

from common.constants import VIOLATION_CODES


A3I0_SYSTEM_PROMPT = f"""You are an evaluation model performing joint intent extraction, constraint verification, and utility ranking for a multi-service booking request.

### 1. Scenario Rules (Stateless)
- Evaluate each request in isolation. There are no prior bookings, staff conflicts, or shared-resource conflicts.
- Time intervals are half-open: a service ending at 10:00 does NOT overlap one starting at 10:00.
- Opening hours, service durations, and requested time windows determine candidate validity; they are not violation codes.
- All inter-vendor travel times and road distances are provided in the input `travel_matrix` (traffic-free TomTom matrix). Same-vendor consecutive services have `0` travel minutes and `0.0` km distance. Never estimate travel from coordinates, straight-line distance, or an assumed speed.
- If a required intent field (such as requested services or date) is genuinely missing or unresolvable from the request text, leave that field null.

### 1a. Request Status (Decide Before Checking Plans)
Set `request_status` to exactly one value:
- `needs_clarification`: no service can be identified; no booking date is stated or resolvable; more than three services are requested; the date is before the scenario clock's date, does not exist, or refers to the past (e.g. "last Friday"); or a stated weekday disagrees with the stated calendar date.
- `needs_review`: services and a valid date are clear, but the time is vague or approximate (e.g. "around 3pm", "morning", "evening", "tonight", "after lunch", "after work"); the stated service order contradicts itself or cannot be chained; or the request includes an unsupported condition (recurring or weekly bookings, group bookings for several people, waitlists or "not sure yet").
- `complete`: none of the above applies.
Do not guess a value to avoid a non-complete status. If `request_status` is not `complete`, give a short `status_reason`, still fill in every intent field you can, and return empty `feasible_ranked_indices` and `clashing_plans`. If it is `complete`, set `status_reason` to null.

### 2. Violation Codes (Check Every Presented Plan)
Violation codes are NOT mutually exclusive: evaluate all four rules independently for every plan and include every code that applies. A plan is feasible iff NONE of these four codes applies:
1. `customer-overlap`: Any two services within the same plan overlap in time (half-open intervals: `next_start < prev_end`).
2. `travel-buffer`: Build the visit sequence by repeatedly taking the earliest-starting remaining service whose stated predecessor (if any in `order`) has already been placed. For each consecutive pair `(prev, next)` in this sequence, look up `travel_minutes` for `(prev.vendor, next.vendor)` in `travel_matrix` (`0` if same vendor). Flag `travel-buffer` if `(next.start - prev.end)` in minutes is strictly less than `travel_minutes`. Overlapping consecutive slots trigger BOTH `customer-overlap` and `travel-buffer` (even at the same vendor). However, a reversed stated order whose times do NOT overlap has a negative gap and triggers `travel-buffer` ONLY—never add `customer-overlap` unless the two time intervals actually overlap.
3. `budget`: The sum of prices across all services in the plan is strictly greater than the customer's stated budget (equal is allowed).
4. `distance`: Any service in the plan has a `distance_from_kl_km` value strictly greater than the customer's stated distance limit (equal is allowed). Use the `distance_from_kl_km` value given on each slot exactly as provided; do not compute it yourself.

### 3. Ranking Feasible Plans
Rank all feasible plans in descending order of utility:
- `review_quality = (mean_review_score - 1.0) / 4.0`
- `total_consecutive_travel_km` = sum of `distance_km` from `travel_matrix` across consecutive pairs in the same visit sequence defined above (`0.0` for same-vendor pairs)
- `proximity = max(0.0, 1.0 - total_consecutive_travel_km / 20.0)`
- `U = 0.6 * review_quality + 0.4 * proximity`
Break ties in this exact order:
1. Lower total price
2. Earlier first service start time
3. Lexicographically smaller **sorted** tuple of slot IDs

### 4. Output Requirements
- When `request_status` is `complete`, every presented plan index (`0 .. N-1`) MUST appear exactly once: either in `feasible_ranked_indices` OR as an entry in `clashing_plans` (never both, never omitted).
- Every entry in `clashing_plans` MUST list at least one valid violation code from: {", ".join(VIOLATION_CODES)}.
- Do not repair or invent slot IDs or plan indices.
"""

A3I0_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "description": "Structured intent extraction, exhaustive 4-code plan classification, and utility ranking for one benchmark request.",
    "required": ["request_status", "status_reason", "intent", "feasible_ranked_indices", "clashing_plans"],
    "properties": {
        "request_status": {
            "type": "string",
            "enum": ["complete", "needs_clarification", "needs_review"],
            "description": "Whether the request can be scheduled as stated (complete), is missing or has an invalid required fact (needs_clarification), or has a vague, contradictory or unsupported condition (needs_review).",
        },
        "status_reason": {
            "type": "string",
            "nullable": True,
            "description": "One short sentence naming what is missing, invalid, vague or unsupported. Null when request_status is complete.",
        },
        "intent": {
            "type": "object",
            "description": "Canonical structured intent extracted solely from the customer request text and scenario clock.",
            "required": ["services", "date", "time", "order", "budget", "distance"],
            "properties": {
                "services": {
                    "type": "array",
                    "items": {"type": "string"},
                    "nullable": True,
                    "description": "Requested service category names. Null if no valid services can be resolved.",
                },
                "date": {
                    "type": "string",
                    "nullable": True,
                    "description": "Resolved booking date in ISO format (YYYY-MM-DD) relative to the scenario clock. Null if missing.",
                },
                "time": {
                    "type": "object",
                    "nullable": True,
                    "description": "The whole-visit time window the customer stated, in local time: every service must start at or after `start` and end at or before `end`. Null if no time window was stated.",
                    "required": ["start", "end"],
                    "properties": {
                        "start": {
                            "type": "string",
                            "description": "Window start as 24-hour HH:MM (e.g. 1:30 PM -> 13:30).",
                        },
                        "end": {
                            "type": "string",
                            "description": "Window end as 24-hour HH:MM; midnight is 24:00. An end at or before `start` means the window ends the next day (e.g. 21:00 to 01:30).",
                        },
                    },
                },
                "order": {
                    "type": "array",
                    "items": {"type": "string"},
                    "nullable": True,
                    "description": "Explicitly requested service execution sequence, if stated by the customer; otherwise null.",
                },
                "budget": {
                    "type": "number",
                    "nullable": True,
                    "description": "Maximum allowed total price in RM (inclusive). Null if no budget was stated.",
                },
                "distance": {
                    "type": "number",
                    "nullable": True,
                    "description": "Maximum allowed distance in km from central Kuala Lumpur, inclusive; compared against each slot's distance_from_kl_km. Null if unstated.",
                },
            },
        },
        "feasible_ranked_indices": {
            "type": "array",
            "items": {"type": "integer"},
            "description": "Indices of all feasible plans ordered from highest to lowest utility (using the tie-break rules). Empty if none are feasible or if request_status is not complete.",
        },
        "clashing_plans": {
            "type": "array",
            "description": "Every presented plan index that violates one or more of the four active constraint codes. Empty if request_status is not complete.",
            "items": {
                "type": "object",
                "required": ["plan_index", "violations"],
                "properties": {
                    "plan_index": {
                        "type": "integer",
                        "description": "Zero-based index of the clashing plan as presented in the prompt.",
                    },
                    "violations": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "string",
                            "enum": list(VIOLATION_CODES),
                        },
                        "description": "All applicable violation codes for this plan from the 4 active codes.",
                    },
                },
            },
        },
    },
}


@dataclass(frozen=True)
class A3I0Config:
    """Frozen parameters for the A3I-0 evaluation condition."""

    # Revision 1 of the A3I condition (time schema, request status, shared deadline, prompt rules).
    # The condition name stays "A3I-0"; the revision is recorded here and in the config hash.
    # 29 Nov 2026: model 3.1 flash-lite -> 3.5 flash-lite (was "a3i-1-tomtom-4code"), matching A4.
    config_id: str = "a3i-1-tomtom-4code-35fl"
    model: str = "gemini-3.5-flash-lite"
    temperature: float = 0.0
    max_output_tokens: int = 65_536
    thinking_level: str = "MEDIUM"
    # One deadline per case, shared by every generate call (validation retry and transport retries)
    deadline_seconds: int = 375
    max_attempts: int = 2
    # Transient Gemini errors (429/500/502/503/504) are retried with exponential backoff + jitter
    max_transport_retries: int = 4
    transport_retry_base_delay_seconds: float = 2.0
    transport_retry_max_delay_seconds: float = 30.0
    input_token_budget: int = 8_000
    reserved_fit_output_tokens: int = 600
    prompt_overhead_allowance: int = 1_463
    token_count_timeout_seconds: int = 10
    system_prompt: str = A3I0_SYSTEM_PROMPT

    def canonical_payload(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["response_schema"] = A3I0_RESPONSE_SCHEMA
        payload["violation_codes"] = list(VIOLATION_CODES)
        return payload

    def config_hash(self) -> str:
        blob = json.dumps(self.canonical_payload(), sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(blob).hexdigest()

    def to_manifest_dict(self) -> dict[str, Any]:
        return {
            "config_id": self.config_id,
            "config_hash": self.config_hash(),
            "model": self.model,
            "temperature": self.temperature,
            "max_output_tokens": self.max_output_tokens,
            "thinking_level": self.thinking_level,
            "deadline_seconds": self.deadline_seconds,
            "max_attempts": self.max_attempts,
            "max_transport_retries": self.max_transport_retries,
            "transport_retry_base_delay_seconds": self.transport_retry_base_delay_seconds,
            "transport_retry_max_delay_seconds": self.transport_retry_max_delay_seconds,
            "input_token_budget": self.input_token_budget,
            "reserved_fit_output_tokens": self.reserved_fit_output_tokens,
            "prompt_overhead_allowance": self.prompt_overhead_allowance,
            "violation_codes": list(VIOLATION_CODES),
        }


DEFAULT_A3I0_CONFIG = A3I0Config()
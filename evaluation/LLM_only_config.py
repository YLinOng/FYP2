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
- If a required intent field (such as requested services or date) is genuinely missing or unresolvable from the request text, leave that field null and return empty plan lists so the run ends in clarification.

### 2. Violation Codes (Check Every Presented Plan)
A plan is feasible iff NONE of these four codes applies:
1. `customer-overlap`: Any two services within the same plan overlap in time (using half-open intervals).
2. `travel-buffer`: For consecutive services in the plan (ordered by the customer's stated order first, then by start time), look up `travel_minutes` for `(from_vendor, to_vendor)` in `travel_matrix` (`0` if same vendor). Flag `travel-buffer` if the gap in minutes between the earlier service's end and the next service's start is strictly less than `travel_minutes` (including negative gaps from reversed stated order or overlapping slots).
3. `budget`: The sum of prices across all services in the plan is strictly greater than the customer's stated budget (equal is allowed).
4. `distance`: Any service in the plan has a `distance_from_kl_km` value strictly greater than the customer's stated distance limit (equal is allowed). Use the `distance_from_kl_km` value given on each slot exactly as provided; do not compute it yourself.

### 3. Ranking Feasible Plans
Rank all feasible plans in descending order of utility:
- `review_quality = (mean_review_score - 1.0) / 4.0`
- `total_consecutive_travel_km` = sum of `distance_km` from `travel_matrix` across consecutive services in the plan (`0.0` for same-vendor pairs)
- `proximity = max(0.0, 1.0 - total_consecutive_travel_km / 20.0)`
- `U = 0.6 * review_quality + 0.4 * proximity`
Break ties in this exact order:
1. Lower total price
2. Earlier first service start time
3. Lexicographically smaller tuple of slot IDs

### 4. Output Requirements
- Every presented plan index (`0 .. N-1`) MUST appear exactly once: either in `feasible_ranked_indices` OR as an entry in `clashing_plans` (never both, never omitted).
- Every entry in `clashing_plans` MUST list at least one valid violation code from: {", ".join(VIOLATION_CODES)}.
- Do not repair or invent slot IDs or plan indices.
"""

A3I0_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "description": "Structured intent extraction, exhaustive 4-code plan classification, and utility ranking for one benchmark request.",
    "required": ["intent", "feasible_ranked_indices", "clashing_plans"],
    "properties": {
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
                    "description": "Whole-visit or per-service time window constraints (e.g., start/end HH:MM). Null if unconstrained.",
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
            "description": "Indices of all feasible plans ordered from highest to lowest utility (using the tie-break rules). Empty if none are feasible or if clarification is required.",
        },
        "clashing_plans": {
            "type": "array",
            "description": "Every presented plan index that violates one or more of the four active constraint codes.",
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

    config_id: str = "a3i-0-tomtom-4code"
    model: str = "gemini-3.1-flash-lite"
    temperature: float = 0.0
    max_output_tokens: int = 65_536
    thinking_budget: int = 8_192
    deadline_seconds: int = 375
    max_attempts: int = 2
    # Input token fit-check settings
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
            "thinking_budget": self.thinking_budget,
            "deadline_seconds": self.deadline_seconds,
            "max_attempts": self.max_attempts,
            "input_token_budget": self.input_token_budget,
            "reserved_fit_output_tokens": self.reserved_fit_output_tokens,
            "prompt_overhead_allowance": self.prompt_overhead_allowance,
            "violation_codes": list(VIOLATION_CODES),
        }


DEFAULT_A3I0_CONFIG = A3I0Config()
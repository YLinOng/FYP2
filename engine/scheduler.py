"""Stateless 4-code violation classifier and utility ranker for IARS.

Active violation codes:
  - customer-overlap : intra-plan half-open time overlap between two services
  - travel-buffer    : consecutive service gap < TomTom travel_minutes
  - budget           : total plan price > stated budget (equal allowed)
  - distance         : any service distance_from_kl_km > stated limit (equal allowed)

Utility formula (feasible plans only):
  review_quality = (mean_review_score - 1.0) / 4.0
  proximity      = max(0.0, 1.0 - total_consecutive_travel_km / 20.0)
  U              = 0.6 * review_quality + 0.4 * proximity

Deterministic tie-break order:
  1. Higher utility U
  2. Lower total price
  3. Earlier first service start time (ISO-8601)
  4. Lexicographically smaller canonical tuple of slot IDs
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping, Sequence

from common.constants import VIOLATION_CODES

# Tolerance for binary float arithmetic so exact boundary equality is allowed
_EPS = 1e-9

# Matches evaluation/scoring.py: (total_price, first_start_iso, canonical_slot_ids)
TieBreaker = tuple[float, str, tuple[str, ...]]
TravelMatrix = Mapping[str, Mapping[str, Mapping[str, float]]]


# ---------------------------------------------------------------------------
# Canonical IDs & parsing helpers
# ---------------------------------------------------------------------------


def make_plan_id(slots: Sequence[Mapping[str, Any]]) -> str:
    """Canonical deterministic plan ID shared across A1, A2, A3I-0, A4, and references."""
    return "|".join(sorted(str(s["slot_id"]) for s in slots))


def canonical_slot_ids(slots: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    """Canonical sorted tuple of slot IDs for deterministic tie-breaking."""
    return tuple(sorted(str(s["slot_id"]) for s in slots))


def _vendor_id(slot: Mapping[str, Any]) -> str:
    vid = slot.get("vendor_id", slot.get("vendor"))
    if vid is None or str(vid) == "":
        raise KeyError(f"Slot {slot.get('slot_id')!r} is missing 'vendor_id'/'vendor'")
    return str(vid)


def _service_name(slot: Mapping[str, Any]) -> str:
    return str(slot.get("service", "")).strip().lower()


def _parse_minutes(ts: str) -> float:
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
    return hours * 60.0 + minutes + seconds / 60.0


def _lookup_travel(
    from_vendor: str,
    to_vendor: str,
    travel_matrix: TravelMatrix,
) -> tuple[float, float]:
    """Return (travel_minutes, distance_km) from the TomTom traffic-free matrix."""
    if from_vendor == to_vendor:
        return 0.0, 0.0
    try:
        entry = travel_matrix[from_vendor][to_vendor]
        return float(entry["travel_minutes"]), float(entry["distance_km"])
    except KeyError as exc:
        raise KeyError(
            f"Missing TomTom travel_matrix entry for ({from_vendor!r} -> {to_vendor!r})"
        ) from exc


def _lookup_kl_distance_km(
    slot: Mapping[str, Any],
    vendor_kl_distances: Mapping[str, float] | None = None,
) -> float:
    """Read precomputed distance from central Kuala Lumpur (km) without falling back to Haversine."""
    if slot.get("distance_from_kl_km") is not None:
        return float(slot["distance_from_kl_km"])
    vid = _vendor_id(slot)
    if vendor_kl_distances is not None and vid in vendor_kl_distances:
        return float(vendor_kl_distances[vid])
    raise KeyError(
        f"Missing 'distance_from_kl_km' on slot {slot.get('slot_id')!r} "
        f"and vendor {vid!r} not in vendor_kl_distances"
    )


def _order_slots_for_travel(
    slots: Sequence[Mapping[str, Any]],
    stated_order: Sequence[str] | None,
) -> list[Mapping[str, Any]]:
    """Visit sequence: the stated order is kept, every other choice goes to the earliest start.

    ``stated_order`` lists services that must happen in that sequence; services not in it are
    free. Repeatedly take the earliest-starting slot whose stated predecessor is already placed.
    """
    def time_key(s: Mapping[str, Any]) -> tuple[float, float, str]:
        return _parse_minutes(str(s["start"])), _parse_minutes(str(s["end"])), str(s["slot_id"])

    chain: list[str] = []
    for svc in stated_order or ():
        key = str(svc).strip().lower()
        if key not in chain:
            chain.append(key)
    predecessor = {after: before for before, after in zip(chain, chain[1:])}

    remaining = sorted(slots, key=time_key)
    placed: set[str] = set()
    sequence: list[Mapping[str, Any]] = []
    while remaining:
        ready = next((s for s in remaining if predecessor.get(_service_name(s), None) in (None, *placed)), None)
        if ready is None:  # a stated service is missing from the plan: fall back to start time
            sequence.extend(remaining)
            break
        sequence.append(ready)
        placed.add(_service_name(ready))
        remaining.remove(ready)
    return sequence


# ---------------------------------------------------------------------------
# Result dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PlanEvaluation:
    """Classification, travel summary, utility, and tie-breaker for one plan."""

    plan_id: str
    slot_ids: tuple[str, ...]
    violations: frozenset[str]
    total_price: float
    total_travel_km: float
    mean_review_score: float
    utility: float | None  # Populated only when feasible
    first_start_iso: str
    tie_breaker: TieBreaker

    @property
    def is_feasible(self) -> bool:
        return len(self.violations) == 0


@dataclass(frozen=True)
class ScheduleResult:
    """Complete deterministic classification and ranking over a candidate universe."""

    evaluations: Mapping[str, PlanEvaluation]
    ranked_feasible: tuple[PlanEvaluation, ...]
    selected_plan_id: str | None

    @property
    def plan_violations(self) -> dict[str, frozenset[str]]:
        return {pid: ev.violations for pid, ev in self.evaluations.items()}

    @property
    def feasible_utilities(self) -> dict[str, float]:
        return {
            ev.plan_id: ev.utility
            for ev in self.ranked_feasible
            if ev.utility is not None
        }

    @property
    def plan_tie_breakers(self) -> dict[str, TieBreaker]:
        return {ev.plan_id: ev.tie_breaker for ev in self.ranked_feasible}

    @property
    def presented_plan_ids(self) -> frozenset[str]:
        return frozenset(self.evaluations.keys())

    def to_reference_dict(self) -> dict[str, Any]:
        """Serialize fields directly compatible with CaseReference in evaluation/runner.py."""
        return {
            "plan_violations": {pid: sorted(codes) for pid, codes in self.plan_violations.items()},
            "feasible_utilities": self.feasible_utilities,
            "ref_best_plan_id": self.selected_plan_id,
            "plan_tie_breakers": {
                pid: [tb[0], tb[1], list(tb[2])]
                for pid, tb in self.plan_tie_breakers.items()
            },
        }


# ---------------------------------------------------------------------------
# Core classifier & ranker
# ---------------------------------------------------------------------------


def classify_plan(
    slots: Sequence[Mapping[str, Any]],
    intent: Mapping[str, Any],
    travel_matrix: TravelMatrix,
    *,
    vendor_kl_distances: Mapping[str, float] | None = None,
) -> PlanEvaluation:
    """Evaluate one multi-service plan against the 4 active codes and compute utility if feasible."""
    if not slots:
        raise ValueError("Cannot classify an empty plan")

    pid = make_plan_id(slots)
    c_slot_ids = canonical_slot_ids(slots)
    violations: set[str] = set()

    # Pre-parse intervals once
    intervals: list[tuple[float, float, str]] = [
        (_parse_minutes(str(s["start"])), _parse_minutes(str(s["end"])), str(s["start"]))
        for s in slots
    ]
    first_start_iso = min(intervals, key=lambda item: (item[0], item[2]))[2]

    # 1. customer-overlap: half-open intra-plan overlap (end == next_start does NOT overlap)
    by_start = sorted(intervals, key=lambda item: (item[0], item[1]))
    for idx in range(len(by_start) - 1):
        _, end_prev, _ = by_start[idx]
        start_next, _, _ = by_start[idx + 1]
        if start_next + _EPS < end_prev:
            violations.add("customer-overlap")
            break

    # 2. travel-buffer: consecutive services in visit sequence (stated order kept, else start time)
    ordered = _order_slots_for_travel(slots, intent.get("order"))
    total_travel_km = 0.0
    for prev_slot, next_slot in zip(ordered, ordered[1:]):
        travel_min, dist_km = _lookup_travel(
            _vendor_id(prev_slot),
            _vendor_id(next_slot),
            travel_matrix,
        )
        total_travel_km += dist_km
        gap_min = _parse_minutes(str(next_slot["start"])) - _parse_minutes(str(prev_slot["end"]))
        if gap_min + _EPS < travel_min:
            violations.add("travel-buffer")

    # 3. budget: total price strictly above stated budget (equal is allowed)
    total_price = sum(float(s["price"]) for s in slots)
    budget = intent.get("budget")
    if budget is not None and total_price > float(budget) + _EPS:
        violations.add("budget")

    # 4. distance: any service farther than stated km limit from central KL (equal is allowed)
    max_distance = intent.get("distance")
    if max_distance is not None:
        limit_km = float(max_distance)
        for slot in slots:
            if _lookup_kl_distance_km(slot, vendor_kl_distances) > limit_km + _EPS:
                violations.add("distance")
                break

    mean_review = sum(float(s["review_score"]) for s in slots) / len(slots)
    tie_breaker: TieBreaker = (round(total_price, 6), first_start_iso, c_slot_ids)

    utility: float | None = None
    if not violations:
        review_quality = (mean_review - 1.0) / 4.0
        proximity = max(0.0, 1.0 - total_travel_km / 20.0)
        utility = 0.6 * review_quality + 0.4 * proximity

    return PlanEvaluation(
        plan_id=pid,
        slot_ids=c_slot_ids,
        violations=frozenset(violations),
        total_price=total_price,
        total_travel_km=total_travel_km,
        mean_review_score=mean_review,
        utility=utility,
        first_start_iso=first_start_iso,
        tie_breaker=tie_breaker,
    )


def _rank_key(ev: PlanEvaluation) -> tuple[float, float, str, tuple[str, ...]]:
    assert ev.utility is not None
    # Round utility to 12 decimals so float-addition noise does not break exact ties
    return (
        -round(ev.utility, 12),
        ev.tie_breaker[0],
        ev.tie_breaker[1],
        ev.tie_breaker[2],
    )


def schedule_plans(
    bound_slots_by_service: Mapping[str, Sequence[Mapping[str, Any]]],
    intent: Mapping[str, Any],
    travel_matrix: TravelMatrix,
    *,
    vendor_kl_distances: Mapping[str, float] | None = None,
) -> ScheduleResult:
    """Classify every plan in the Cartesian product and rank feasible plans."""
    if not bound_slots_by_service or any(len(pool) == 0 for pool in bound_slots_by_service.values()):
        return ScheduleResult(evaluations={}, ranked_feasible=(), selected_plan_id=None)

    ordered_services = sorted(bound_slots_by_service.keys())
    evaluations: dict[str, PlanEvaluation] = {}
    feasible: list[PlanEvaluation] = []

    for combo in itertools.product(*(bound_slots_by_service[svc] for svc in ordered_services)):
        ev = classify_plan(
            combo,
            intent,
            travel_matrix,
            vendor_kl_distances=vendor_kl_distances,
        )
        evaluations[ev.plan_id] = ev
        if ev.is_feasible:
            feasible.append(ev)

    feasible.sort(key=_rank_key)
    selected_plan_id = feasible[0].plan_id if feasible else None

    return ScheduleResult(
        evaluations=evaluations,
        ranked_feasible=tuple(feasible),
        selected_plan_id=selected_plan_id,
    )
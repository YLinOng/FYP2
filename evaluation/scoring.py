"""Evaluation scoring for IARS conditions (A1, A2, A3I-0, A4) — Layers 1–3 only.

Produces:
  1. case_scores.jsonl — per-case ledger (Layers 1–3 + 6-status outcome)
  2. summary.json      — stratified aggregates + paired McNemar / BCa bootstrap
  3. tables.md         — Tables A (core matrix), B (6-status ledger), C (paired deltas)
"""

from __future__ import annotations

import inspect
import json
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Mapping, Sequence

import numpy as np
from scipy import stats

# v4: intent fields are compared across formats (time_window/order_edges/budget_rm/distance_km
# in references vs time/order/budget/distance in predictions), see _intent_view.
SCHEMA_VERSION = "iars-scoring-v4-4code"

ConditionName = Literal["A1", "A2", "A3I-0", "A4"]
CONDITIONS: tuple[ConditionName, ...] = ("A1", "A2", "A3I-0", "A4")

INTENT_FIELDS: tuple[str, ...] = (
    "services",
    "date",
    "time",
    "order",
    "budget",
    "distance",
)

from common.constants import VIOLATION_CODES

OUTCOME_STATUSES: tuple[str, ...] = (
    "correct",
    "incorrect_feasible",
    "incorrect_clashing",
    "needs_review_or_clarification",
    "unsupported_input",
    "technical_failure",
)

STRATA_ORDER: tuple[str, ...] = (
    "all",
    "full_universe",
    "universe_truncated_matched",
    "form_representable",
    "feasible_exists",
    "infeasible",
)

DEFAULT_PAIRED_CONTRASTS: tuple[tuple[ConditionName, ConditionName, str], ...] = (
    ("A4", "A2", "all"),
    ("A4", "A3I-0", "full_universe"),
    ("A4", "A3I-0", "universe_truncated_matched"),
    ("A4", "A1", "form_representable"),
)

# Tie-break tuple per protocol: (total_price, first_start_iso, sorted_or_ordered_slot_ids)
TieBreaker = tuple[float, str, tuple[str, ...]]


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CaseReference:
    """Ground-truth reference for one benchmark case (opened only during scoring)."""

    case_id: str
    canonical_intent: Mapping[str, Any]
    form_representable: bool
    is_ambiguous: bool
    # Map plan_id -> frozenset of active violation codes (empty => feasible)
    plan_violations: Mapping[str, frozenset[str]]
    # Map plan_id -> utility score for feasible plans
    feasible_utilities: Mapping[str, float]
    ref_best_plan_id: str | None  # None when no feasible plan exists
    # Deterministic protocol tie-breakers for feasible plans (required for trimmed subsets)
    plan_tie_breakers: Mapping[str, TieBreaker] = field(default_factory=dict)
    # Optional pack curation marker (e.g., "approved" / "gold" / "draft" in iars-fresh-v1)
    gold_status: str | None = None

    @property
    def has_feasible_plan(self) -> bool:
        return self.ref_best_plan_id is not None


@dataclass(frozen=True)
class ConditionPrediction:
    """Normalized execution output from an adapter for one case."""

    case_id: str
    condition: ConditionName
    config_id: str
    status: str
    status_reason: str | None = None
    intent_candidate_mismatch: bool = False
    oracle_intent_used: bool = False
    universe_status: Literal["full", "universe_truncated"] = "full"
    extracted_intent: Mapping[str, Any] | None = None
    selected_plan_id: str | None = None
    predicted_plan_violations: Mapping[str, frozenset[str]] | None = None
    presented_plan_ids: frozenset[str] = field(default_factory=frozenset)

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "condition": self.condition,
            "config_id": self.config_id,
            "status": self.status,
            "status_reason": self.status_reason,
            "intent_candidate_mismatch": self.intent_candidate_mismatch,
            "oracle_intent_used": self.oracle_intent_used,
            "universe_status": self.universe_status,
            "extracted_intent": dict(self.extracted_intent) if self.extracted_intent is not None else None,
            "selected_plan_id": self.selected_plan_id,
            "predicted_plan_violations": (
                {pid: sorted(codes) for pid, codes in self.predicted_plan_violations.items()}
                if self.predicted_plan_violations is not None
                else None
            ),
            "presented_plan_ids": sorted(self.presented_plan_ids),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ConditionPrediction:
        raw_viol = data.get("predicted_plan_violations")
        parsed_viol = (
            {str(pid): frozenset(codes) for pid, codes in raw_viol.items()}
            if raw_viol is not None
            else None
        )
        return cls(
            case_id=str(data["case_id"]),
            condition=data["condition"],
            config_id=str(data["config_id"]),
            status=str(data["status"]),
            status_reason=data.get("status_reason"),
            intent_candidate_mismatch=bool(data.get("intent_candidate_mismatch", False)),
            oracle_intent_used=bool(data.get("oracle_intent_used", False)),
            universe_status=data.get("universe_status", "full"),
            extracted_intent=data.get("extracted_intent"),
            selected_plan_id=data.get("selected_plan_id"),
            predicted_plan_violations=parsed_viol,
            presented_plan_ids=frozenset(data.get("presented_plan_ids") or ()),
        )


def filter_gold_references(
    references: Sequence[CaseReference],
    *,
    allowed_gold_statuses: Sequence[str] | None = ("approved", "gold"),
    allow_unmarked: bool = True,
) -> list[CaseReference]:
    """Exclude non-gold / draft cases when evaluating curated packs like iars-fresh-v1."""
    if allowed_gold_statuses is None:
        return list(references)
    allowed = {s.lower() for s in allowed_gold_statuses}
    kept: list[CaseReference] = []
    for ref in references:
        if ref.gold_status is None:
            if allow_unmarked:
                kept.append(ref)
        elif ref.gold_status.lower() in allowed:
            kept.append(ref)
    return kept


# ---------------------------------------------------------------------------
# Subtask helpers (intent + 4-code plan classification)
# ---------------------------------------------------------------------------


def _clock_minutes(value: Any) -> int | None:
    """'HH:MM' -> minutes from midnight ('24:00' -> 1440); None when not a clock."""
    text = str(value).strip()
    parts = text.split(":")
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        return None
    hours, minutes = int(parts[0]), int(parts[1])
    return hours * 60 + minutes if minutes < 60 and hours * 60 + minutes <= 1440 else None


def _first(intent: Mapping[str, Any], *keys: str) -> Any:
    return next((intent[k] for k in keys if intent.get(k) is not None), None)


def _intent_view(intent: Mapping[str, Any] | None) -> dict[str, Any]:
    """One comparable value per INTENT_FIELDS entry, from either intent format.

    Predictions (engine, A3I-0, A4) use ``time`` {start, end: 'HH:MM'}, ``order`` (service names
    in sequence), ``budget`` and ``distance``. References (canonical_intent) use ``time_window``
    {start_min, end_min (absolute, so 01:30 next day = 1530)}, ``order_edges`` (index pairs into
    ``services``), ``budget_rm`` and ``distance_km``. Normalised forms:
      services -> frozenset of lower-case names
      date     -> 'YYYY-MM-DD'
      time     -> (start_min, end_min); an end at or before the start is the next day. A window
                  that cannot be read this way (e.g. per-service) is kept as sorted items, so it
                  never equals a reference window.
      order    -> frozenset of (earlier, later) lower-case service pairs; empty -> None
      budget, distance -> float rounded to 6 places
    """
    intent = intent or {}
    services = intent.get("services")
    names = [str(s).strip().lower() for s in services] if isinstance(services, (list, tuple)) else []
    view: dict[str, Any] = {
        "services": frozenset(names) if services is not None else None,
        "date": str(intent["date"]).strip()[:10] if intent.get("date") else None,
    }

    window = intent.get("time_window")
    time_value = intent.get("time")
    if isinstance(window, Mapping) and window.get("start_min") is not None and window.get("end_min") is not None:
        start, end = int(window["start_min"]), int(window["end_min"])
        if window.get("end_day_offset") and end <= start:
            end += 1440
        view["time"] = (start, end)
    elif isinstance(time_value, Mapping) and set(time_value) <= {"start", "end"}:
        start, end = _clock_minutes(time_value.get("start")), _clock_minutes(time_value.get("end"))
        if start is not None and end is not None and end <= start:
            end += 1440
        view["time"] = (start, end) if (start is not None or end is not None) else None
    elif isinstance(time_value, Mapping):
        view["time"] = tuple(sorted((str(k), json.dumps(v, sort_keys=True)) for k, v in time_value.items()))
    else:
        view["time"] = None

    pairs: set[tuple[str, str]] = set()
    edges, order = intent.get("order_edges"), intent.get("order")
    if isinstance(edges, (list, tuple)):
        for edge in edges:
            if isinstance(edge, (list, tuple)) and len(edge) == 2 and all(isinstance(i, int) for i in edge) \
                    and max(edge) < len(names):
                pairs.add((names[edge[0]], names[edge[1]]))
    if isinstance(order, (list, tuple)):
        if all(isinstance(item, (list, tuple)) and len(item) == 2 for item in order):
            pairs |= {(str(a).strip().lower(), str(b).strip().lower()) for a, b in order}
        else:
            chain = [str(s).strip().lower() for s in order]
            pairs |= set(zip(chain, chain[1:]))
    view["order"] = frozenset(pairs) or None

    for name, keys in (("budget", ("budget", "budget_rm")), ("distance", ("distance", "distance_km"))):
        value = _first(intent, *keys)
        try:
            view[name] = round(float(value), 6) if value is not None else None
        except (TypeError, ValueError):
            view[name] = str(value)
    return view


def score_intent(
    pred_intent: Mapping[str, Any] | None,
    ref_intent: Mapping[str, Any],
) -> tuple[bool, dict[str, dict[str, int]]]:
    """Compute exact intent match and per-field TP/FP/FN counts."""
    pred_view = _intent_view(pred_intent)
    ref_view = _intent_view(ref_intent)
    field_counts: dict[str, dict[str, int]] = {}
    exact_match = True

    for name in INTENT_FIELDS:
        p_val = pred_view[name]
        r_val = ref_view[name]

        if name == "services":
            p_set = p_val if isinstance(p_val, frozenset) else frozenset()
            r_set = r_val if isinstance(r_val, frozenset) else frozenset()
            tp = len(p_set & r_set)
            fp = len(p_set - r_set)
            fn = len(r_set - p_set)
            if p_set != r_set:
                exact_match = False
        else:
            if r_val is None and p_val is None:
                tp, fp, fn = 0, 0, 0
            elif r_val is not None and p_val == r_val:
                tp, fp, fn = 1, 0, 0
            elif r_val is None and p_val is not None:
                tp, fp, fn = 0, 1, 0
                exact_match = False
            elif r_val is not None and p_val is None:
                tp, fp, fn = 0, 0, 1
                exact_match = False
            else:
                tp, fp, fn = 0, 1, 1
                exact_match = False

        field_counts[name] = {"tp": tp, "fp": fp, "fn": fn}

    return exact_match, field_counts


def score_plan_classification(
    pred_violations: Mapping[str, frozenset[str]] | None,
    ref_violations: Mapping[str, frozenset[str]],
    matched_plan_ids: Sequence[str],
) -> tuple[bool, dict[str, Any]]:
    """Compute binary feasibility and 4-code violation counts over matched plans."""
    pred_violations = pred_violations or {}
    active_set = frozenset(VIOLATION_CODES)
    bin_tp = bin_fp = bin_fn = bin_tn = 0
    code_counts = {code: {"tp": 0, "fp": 0, "fn": 0} for code in VIOLATION_CODES}
    all_labels_exact = (len(pred_violations) == 0) if not matched_plan_ids else True

    for pid in matched_plan_ids:
        ref_codes = ref_violations.get(pid, frozenset()) & active_set
        if pid not in pred_violations:
            all_labels_exact = False
            pred_codes: frozenset[str] = frozenset()
            pred_feasible = False
        else:
            pred_codes = pred_violations[pid]
            pred_feasible = len(pred_codes) == 0

        ref_feasible = len(ref_codes) == 0
        if pred_codes != ref_codes:
            all_labels_exact = False

        if ref_feasible and pred_feasible:
            bin_tp += 1
        elif not ref_feasible and pred_feasible:
            bin_fp += 1
        elif ref_feasible and not pred_feasible:
            bin_fn += 1
        else:
            bin_tn += 1

        for code in VIOLATION_CODES:
            in_ref = code in ref_codes
            in_pred = code in pred_codes
            if in_ref and in_pred:
                code_counts[code]["tp"] += 1
            elif not in_ref and in_pred:
                code_counts[code]["fp"] += 1
            elif in_ref and not in_pred:
                code_counts[code]["fn"] += 1

    return all_labels_exact, {
        "binary_feasible": {"tp": bin_tp, "fp": bin_fp, "fn": bin_fn, "tn": bin_tn},
        "violations": code_counts,
    }


def _best_plan_on_subset(
    ref: CaseReference,
    subset_plan_ids: Sequence[str],
) -> tuple[str | None, float | None]:
    """Deterministically select reference-best plan on a trimmed universe.

    Protocol tie-break order: highest utility, lowest total price, earliest first start, slot IDs.
    """
    subset = set(subset_plan_ids)
    if ref.ref_best_plan_id is not None and ref.ref_best_plan_id in subset:
        return ref.ref_best_plan_id, ref.feasible_utilities[ref.ref_best_plan_id]

    feasible_in_subset = [pid for pid in subset_plan_ids if pid in ref.feasible_utilities]
    if not feasible_in_subset:
        return None, None

    def _sort_key(pid: str) -> tuple[float, float, str, tuple[str, ...]]:
        tb = ref.plan_tie_breakers.get(pid, (float("inf"), "", (pid,)))
        # Round like engine/scheduler.py _rank_key so float noise cannot break exact utility ties
        return (-round(float(ref.feasible_utilities[pid]), 12), float(tb[0]), str(tb[1]), tuple(tb[2]))

    best_pid = min(feasible_in_subset, key=_sort_key)
    return best_pid, float(ref.feasible_utilities[best_pid])


# ---------------------------------------------------------------------------
# Per-case scoring (produces case_scores.jsonl records)
# ---------------------------------------------------------------------------


def score_case(
    ref: CaseReference,
    pred: ConditionPrediction,
    *,
    split: Literal["dev", "held_out"] = "held_out",
    record_scope: Literal["primary", "matched_a3i0"] = "primary",
    matched_plan_ids: Sequence[str] | None = None,
    universe_status_override: Literal["full", "universe_truncated"] | None = None,
) -> dict[str, Any]:
    """Score one (case, condition) execution into the v3 4-code per-case schema."""
    is_a1 = pred.condition == "A1"
    u_status = universe_status_override or pred.universe_status

    if matched_plan_ids is not None:
        eval_plan_ids = tuple(sorted(pid for pid in matched_plan_ids if pid in ref.plan_violations))
    elif u_status == "universe_truncated" and pred.presented_plan_ids:
        eval_plan_ids = tuple(sorted(pid for pid in pred.presented_plan_ids if pid in ref.plan_violations))
    else:
        eval_plan_ids = tuple(sorted(ref.plan_violations.keys()))

    if record_scope == "primary" and u_status == "full":
        ref_best_id = ref.ref_best_plan_id
        ref_best_util = ref.feasible_utilities.get(ref_best_id) if ref_best_id is not None else None
    else:
        ref_best_id, ref_best_util = _best_plan_on_subset(ref, eval_plan_ids)

    has_feasible = ref_best_id is not None

    outcome: str
    outcome_reason: str | None = pred.status_reason
    completed = False
    abstained = False
    strict_correct = False
    top1_matches_ref_best = False
    top1_feasible: bool | None = None
    utility_selected: float | None = None
    utility_regret: float | None = None
    subtask_fidelity: dict[str, Any] | None = None

    if pred.status in {"timeout", "schema_invalid", "unavailable", "adapter_error"}:
        outcome = "technical_failure"
        outcome_reason = outcome_reason or pred.status
    elif pred.status in {"unsupported_input", "outside_research_scope", "no_form_representation"}:
        outcome = "unsupported_input"
        outcome_reason = outcome_reason or pred.status
    elif pred.status in {"needs_review", "clarification"}:
        outcome = "needs_review_or_clarification"
        outcome_reason = outcome_reason or pred.status
        abstained = True
    else:
        completed = True
        if ref.is_ambiguous:
            # Completing an ambiguous/out-of-scope case instead of abstaining is always wrong
            strict_correct = False
            top1_matches_ref_best = False
            top1_feasible = False
            outcome = "incorrect_clashing"
            outcome_reason = "completed_ambiguous_case"
            if not is_a1:
                intent_exact, field_counts = score_intent(pred.extracted_intent, ref.canonical_intent)
                _, plan_cls = score_plan_classification(
                    pred.predicted_plan_violations,
                    ref.plan_violations,
                    eval_plan_ids,
                )
                subtask_fidelity = {
                    "intent_exact_match": intent_exact,
                    "intent_fields": field_counts,
                    "plan_classification": plan_cls,
                }
        else:
            sel_id = pred.selected_plan_id
            top1_matches_ref_best = sel_id == ref_best_id

            if has_feasible:
                top1_feasible = (
                    sel_id is not None
                    and sel_id in ref.feasible_utilities
                    and sel_id in eval_plan_ids
                )
            else:
                top1_feasible = sel_id is None

            if has_feasible and top1_feasible and sel_id is not None and ref_best_util is not None:
                utility_selected = float(ref.feasible_utilities[sel_id])
                utility_regret = max(0.0, float(ref_best_util) - utility_selected)

            if is_a1:
                strict_correct = top1_matches_ref_best
                subtask_fidelity = None
                if strict_correct:
                    outcome = "correct"
                    outcome_reason = None
                elif top1_feasible:
                    outcome = "incorrect_feasible"
                    if utility_regret is not None and utility_regret <= 1e-9:
                        outcome_reason = "tie_break_mismatch"
                    else:
                        outcome_reason = "suboptimal_plan"
                else:
                    outcome = "incorrect_clashing"
                    outcome_reason = (
                        "plan_returned_when_infeasible"
                        if not has_feasible
                        else ("false_infeasible" if sel_id is None else "clashing_top1_plan")
                    )
            else:
                intent_exact, field_counts = score_intent(pred.extracted_intent, ref.canonical_intent)
                labels_exact, plan_cls = score_plan_classification(
                    pred.predicted_plan_violations,
                    ref.plan_violations,
                    eval_plan_ids,
                )
                subtask_fidelity = {
                    "intent_exact_match": intent_exact,
                    "intent_fields": field_counts,
                    "plan_classification": plan_cls,
                }

                strict_correct = (
                    (not pred.intent_candidate_mismatch)
                    and intent_exact
                    and labels_exact
                    and top1_matches_ref_best
                )

                if strict_correct:
                    outcome = "correct"
                    outcome_reason = None
                elif top1_feasible:
                    outcome = "incorrect_feasible"
                    if pred.intent_candidate_mismatch:
                        outcome_reason = "intent_candidate_mismatch"
                    elif not top1_matches_ref_best:
                        if utility_regret is not None and utility_regret <= 1e-9:
                            outcome_reason = "tie_break_mismatch"
                        else:
                            outcome_reason = "suboptimal_plan"
                    elif not intent_exact:
                        outcome_reason = "intent_mismatch"
                    else:
                        outcome_reason = "mislabelled_decoy_plan"
                else:
                    outcome = "incorrect_clashing"
                    if pred.intent_candidate_mismatch:
                        outcome_reason = "intent_candidate_mismatch"
                    elif not has_feasible:
                        outcome_reason = "plan_returned_when_infeasible"
                    elif sel_id is None:
                        outcome_reason = "false_infeasible"
                    else:
                        outcome_reason = "clashing_top1_plan"

    return {
        "schema_version": SCHEMA_VERSION,
        "case_id": ref.case_id,
        "condition": pred.condition,
        "config_id": pred.config_id,
        "split": split,
        "record_scope": record_scope,
        "gold_status": ref.gold_status,
        "strata": {
            "universe_status": u_status,
            "matched_universe_plan_count": len(eval_plan_ids),
            "form_representable": ref.form_representable,
            "has_feasible_plan": has_feasible,
            "is_ambiguous": ref.is_ambiguous,
        },
        "outcome": outcome,
        "outcome_reason": outcome_reason,
        "oracle_intent_used": True if is_a1 else pred.oracle_intent_used,
        "end_to_end": {
            "strict_correct": strict_correct,
            "top1_matches_ref_best": top1_matches_ref_best,
            "top1_feasible": top1_feasible,
            "utility_selected": utility_selected,
            "utility_ref_best": float(ref_best_util) if ref_best_util is not None else None,
            "utility_regret": utility_regret,
        },
        "selective_risk": {
            "completed": completed,
            "abstained": abstained,
            "false_abstention": abstained if not ref.is_ambiguous else None,
            "safe_abstention": abstained if ref.is_ambiguous else None,
        },
        "subtask_fidelity": subtask_fidelity,
    }


# ---------------------------------------------------------------------------
# Aggregation & paired statistics (produces summary.json)
# ---------------------------------------------------------------------------


def _safe_rate(num: int, den: int) -> float | None:
    return (num / den) if den > 0 else None


def _safe_f1(tp: int, fp: int, fn: int) -> float | None:
    denom = 2 * tp + fp + fn
    return (2 * tp / denom) if denom > 0 else None


def _filter_stratum(records: Sequence[dict[str, Any]], stratum: str) -> list[dict[str, Any]]:
    if stratum == "all":
        return [r for r in records if r["record_scope"] == "primary"]
    if stratum == "full_universe":
        return [
            r
            for r in records
            if r["record_scope"] == "primary" and r["strata"]["universe_status"] == "full"
        ]
    if stratum == "universe_truncated_matched":
        matched = [
            r
            for r in records
            if r["record_scope"] == "matched_a3i0"
            and r["strata"]["universe_status"] == "universe_truncated"
        ]
        if matched:
            return matched
        return [
            r
            for r in records
            if r["record_scope"] == "primary"
            and r["strata"]["universe_status"] == "universe_truncated"
        ]
    if stratum == "form_representable":
        return [
            r
            for r in records
            if r["record_scope"] == "primary" and r["strata"]["form_representable"]
        ]
    if stratum == "feasible_exists":
        return [
            r
            for r in records
            if r["record_scope"] == "primary" and r["strata"]["has_feasible_plan"]
        ]
    if stratum == "infeasible":
        return [
            r
            for r in records
            if r["record_scope"] == "primary" and not r["strata"]["has_feasible_plan"]
        ]
    raise ValueError(f"Unknown stratum: {stratum}")


def aggregate_stratum(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Compute Layers 1–3 aggregate metrics and denominators for one stratum."""
    n_total = len(records)
    outcome_counts = {status: 0 for status in OUTCOME_STATUSES}
    for r in records:
        outcome_counts[r["outcome"]] += 1

    completed_recs = [r for r in records if r["selective_risk"]["completed"]]
    n_completed = len(completed_recs)

    regrets = [
        r["end_to_end"]["utility_regret"]
        for r in completed_recs
        if r["end_to_end"]["utility_regret"] is not None
    ]
    n_feasible_completed = len(regrets)

    clear_recs = [r for r in records if not r["strata"]["is_ambiguous"]]
    ambig_recs = [r for r in records if r["strata"]["is_ambiguous"]]
    n_clear = len(clear_recs)
    n_ambiguous = len(ambig_recs)

    strict_correct_n = sum(1 for r in records if r["end_to_end"]["strict_correct"])
    top1_best_n = sum(1 for r in records if r["end_to_end"]["top1_matches_ref_best"])
    top1_feas_n = sum(1 for r in completed_recs if r["end_to_end"]["top1_feasible"] is True)
    false_abstain_n = sum(1 for r in clear_recs if r["selective_risk"]["false_abstention"] is True)
    safe_abstain_n = sum(1 for r in ambig_recs if r["selective_risk"]["safe_abstention"] is True)

    fidelity_recs = [r for r in records if r["subtask_fidelity"] is not None]
    if fidelity_recs:
        intent_em_n = sum(1 for r in fidelity_recs if r["subtask_fidelity"]["intent_exact_match"])
        intent_field_f1: dict[str, float | None] = {}
        for name in INTENT_FIELDS:
            tp = sum(r["subtask_fidelity"]["intent_fields"][name]["tp"] for r in fidelity_recs)
            fp = sum(r["subtask_fidelity"]["intent_fields"][name]["fp"] for r in fidelity_recs)
            fn = sum(r["subtask_fidelity"]["intent_fields"][name]["fn"] for r in fidelity_recs)
            intent_field_f1[name] = _safe_f1(tp, fp, fn)

        b_tp = sum(r["subtask_fidelity"]["plan_classification"]["binary_feasible"]["tp"] for r in fidelity_recs)
        b_fp = sum(r["subtask_fidelity"]["plan_classification"]["binary_feasible"]["fp"] for r in fidelity_recs)
        b_fn = sum(r["subtask_fidelity"]["plan_classification"]["binary_feasible"]["fn"] for r in fidelity_recs)
        plan_bin_f1 = _safe_f1(b_tp, b_fp, b_fn)

        per_code_f1: dict[str, float | None] = {}
        for code in VIOLATION_CODES:
            tp = sum(r["subtask_fidelity"]["plan_classification"]["violations"][code]["tp"] for r in fidelity_recs)
            fp = sum(r["subtask_fidelity"]["plan_classification"]["violations"][code]["fp"] for r in fidelity_recs)
            fn = sum(r["subtask_fidelity"]["plan_classification"]["violations"][code]["fn"] for r in fidelity_recs)
            per_code_f1[code] = _safe_f1(tp, fp, fn)

        valid_codes = [v for v in per_code_f1.values() if v is not None]
        macro_f1 = float(np.mean(valid_codes)) if valid_codes else None

        subtask_block: dict[str, Any] | None = {
            "intent_exact_match_rate": _safe_rate(intent_em_n, n_total),
            "intent_field_f1": intent_field_f1,
            "plan_binary_feasible_f1": plan_bin_f1,
            "plan_violation_macro_f1": macro_f1,
            "plan_violation_per_code_f1": per_code_f1,
        }
    else:
        subtask_block = None

    return {
        "denominators": {
            "n_total": n_total,
            "n_completed": n_completed,
            "n_feasible_completed": n_feasible_completed,
            "n_clear": n_clear,
            "n_ambiguous": n_ambiguous,
        },
        "outcome_counts": outcome_counts,
        "end_to_end": {
            "solving_rate": _safe_rate(strict_correct_n, n_total),
            "top1_best_match_rate": _safe_rate(top1_best_n, n_total),
            "top1_feasibility_rate": _safe_rate(top1_feas_n, n_completed),
            "mean_utility_regret": float(np.mean(regrets)) if regrets else None,
        },
        "selective_risk": {
            "selective_accuracy": _safe_rate(strict_correct_n, n_completed),
            "automation_coverage": _safe_rate(n_completed, n_total),
            "false_abstention_rate": _safe_rate(false_abstain_n, n_clear),
            "safe_abstention_rate": _safe_rate(safe_abstain_n, n_ambiguous),
        },
        "subtask_fidelity": subtask_block,
    }


def _scipy_bootstrap_kwargs(seed: int) -> dict[str, Any]:
    sig = inspect.signature(stats.bootstrap)
    rng = np.random.default_rng(seed)
    return {"rng": rng} if "rng" in sig.parameters else {"random_state": rng}


def _paired_bootstrap_diff(
    diffs: np.ndarray,
    *,
    n_resamples: int = 10_000,
    seed: int = 42,
) -> tuple[float | None, list[float] | None, str]:
    if diffs.size == 0:
        return None, None, "none"
    point = float(np.mean(diffs))
    if diffs.size < 2 or np.all(diffs == diffs[0]):
        return point, [point, point], "degenerate"

    def _mean_stat(x: np.ndarray, axis: int = -1) -> np.ndarray:
        return np.mean(x, axis=axis)

    for method in ("BCa", "percentile"):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                res = stats.bootstrap(
                    (diffs,),
                    statistic=_mean_stat,
                    n_resamples=n_resamples,
                    confidence_level=0.95,
                    method=method,
                    vectorized=True,
                    **_scipy_bootstrap_kwargs(seed),
                )
            lo, hi = float(res.confidence_interval.low), float(res.confidence_interval.high)
            if np.isfinite(lo) and np.isfinite(hi):
                return point, [lo, hi], method
        except Exception:
            continue
    return point, [point, point], "fallback_point"


def _mcnemar_and_ci(
    a_vals: np.ndarray,
    b_vals: np.ndarray,
    *,
    n_resamples: int = 10_000,
    seed: int = 42,
) -> dict[str, Any]:
    n = int(a_vals.size)
    if n == 0:
        return {
            "n_paired_valid": 0,
            "delta_a_minus_b": None,
            "ci_95": None,
            "ci_method": "none",
            "mcnemar_table": {"both_pass": 0, "a_only": 0, "b_only": 0, "both_fail": 0},
            "mcnemar_exact_p": None,
        }

    both_pass = int(np.sum((a_vals == 1) & (b_vals == 1)))
    a_only = int(np.sum((a_vals == 1) & (b_vals == 0)))
    b_only = int(np.sum((a_vals == 0) & (b_vals == 1)))
    both_fail = int(np.sum((a_vals == 0) & (b_vals == 0)))
    discordant = a_only + b_only
    p_val = float(stats.binomtest(min(a_only, b_only), discordant, 0.5).pvalue) if discordant > 0 else 1.0

    delta, ci_95, ci_method = _paired_bootstrap_diff(
        (a_vals - b_vals).astype(float),
        n_resamples=n_resamples,
        seed=seed,
    )
    return {
        "n_paired_valid": n,
        "delta_a_minus_b": delta,
        "ci_95": ci_95,
        "ci_method": ci_method,
        "mcnemar_table": {
            "both_pass": both_pass,
            "a_only": a_only,
            "b_only": b_only,
            "both_fail": both_fail,
        },
        "mcnemar_exact_p": p_val,
    }


def _paired_bootstrap_macro_f1(
    recs_a: Sequence[dict[str, Any]],
    recs_b: Sequence[dict[str, Any]],
    *,
    n_resamples: int = 10_000,
    seed: int = 42,
) -> dict[str, Any]:
    """Case-level paired bootstrap 95% CI on 4-code violation Macro-F1 delta (A - B)."""
    valid_pairs = [
        (ra, rb)
        for ra, rb in zip(recs_a, recs_b)
        if ra["subtask_fidelity"] is not None and rb["subtask_fidelity"] is not None
    ]
    n = len(valid_pairs)
    if n == 0:
        return {"n_paired_valid": 0, "delta_a_minus_b": None, "ci_95": None, "ci_method": "none"}

    def _to_array(recs: Sequence[dict[str, Any]]) -> np.ndarray:
        arr = np.zeros((len(recs), len(VIOLATION_CODES), 3), dtype=np.float64)
        for i, rec in enumerate(recs):
            viol = rec["subtask_fidelity"]["plan_classification"]["violations"]
            for j, code in enumerate(VIOLATION_CODES):
                arr[i, j, 0] = viol[code]["tp"]
                arr[i, j, 1] = viol[code]["fp"]
                arr[i, j, 2] = viol[code]["fn"]
        return arr

    arr_a = _to_array([p[0] for p in valid_pairs])
    arr_b = _to_array([p[1] for p in valid_pairs])

    def _macro_f1_from_summed(summed: np.ndarray) -> np.ndarray:
        tp = summed[..., 0]
        fp = summed[..., 1]
        fn = summed[..., 2]
        denom = 2.0 * tp + fp + fn
        valid = denom > 0
        f1 = np.where(valid, (2.0 * tp) / np.where(valid, denom, 1.0), np.nan)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            return np.nanmean(f1, axis=-1)

    def _stat(idx: np.ndarray, axis: int = -1) -> np.ndarray:
        idx_int = idx.astype(np.int64)
        sum_a = np.sum(arr_a[idx_int], axis=-3)
        sum_b = np.sum(arr_b[idx_int], axis=-3)
        return _macro_f1_from_summed(sum_a) - _macro_f1_from_summed(sum_b)

    point = float(_stat(np.arange(n)))
    if not np.isfinite(point):
        return {"n_paired_valid": n, "delta_a_minus_b": None, "ci_95": None, "ci_method": "none"}
    if n < 2:
        return {"n_paired_valid": n, "delta_a_minus_b": point, "ci_95": [point, point], "ci_method": "degenerate"}

    for method in ("BCa", "percentile"):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                res = stats.bootstrap(
                    (np.arange(n),),
                    statistic=_stat,
                    n_resamples=n_resamples,
                    confidence_level=0.95,
                    method=method,
                    vectorized=True,
                    **_scipy_bootstrap_kwargs(seed),
                )
            lo, hi = float(res.confidence_interval.low), float(res.confidence_interval.high)
            if np.isfinite(lo) and np.isfinite(hi):
                return {
                    "n_paired_valid": n,
                    "delta_a_minus_b": point,
                    "ci_95": [lo, hi],
                    "ci_method": method,
                }
        except Exception:
            continue
    return {"n_paired_valid": n, "delta_a_minus_b": point, "ci_95": [point, point], "ci_method": "fallback_point"}


def compare_pair(
    cond_a: ConditionName,
    cond_b: ConditionName,
    recs_a_all: Sequence[dict[str, Any]],
    recs_b_all: Sequence[dict[str, Any]],
    *,
    stratum: str,
    n_resamples: int = 10_000,
    seed: int = 42,
) -> dict[str, Any]:
    map_a = {r["case_id"]: r for r in _filter_stratum(recs_a_all, stratum)}
    map_b = {r["case_id"]: r for r in _filter_stratum(recs_b_all, stratum)}
    common_ids = sorted(set(map_a) & set(map_b))
    recs_a = [map_a[cid] for cid in common_ids]
    recs_b = [map_b[cid] for cid in common_ids]

    solve_a = np.array([1 if r["end_to_end"]["strict_correct"] else 0 for r in recs_a], dtype=np.int64)
    solve_b = np.array([1 if r["end_to_end"]["strict_correct"] else 0 for r in recs_b], dtype=np.int64)

    top1_a = np.array([1 if r["end_to_end"]["top1_matches_ref_best"] else 0 for r in recs_a], dtype=np.int64)
    top1_b = np.array([1 if r["end_to_end"]["top1_matches_ref_best"] else 0 for r in recs_b], dtype=np.int64)

    feas_pairs = [
        (ra["end_to_end"]["top1_feasible"], rb["end_to_end"]["top1_feasible"])
        for ra, rb in zip(recs_a, recs_b)
        if ra["end_to_end"]["top1_feasible"] is not None and rb["end_to_end"]["top1_feasible"] is not None
    ]
    feas_a = np.array([1 if a else 0 for a, _ in feas_pairs], dtype=np.int64)
    feas_b = np.array([1 if b else 0 for _, b in feas_pairs], dtype=np.int64)

    regret_diffs = np.array(
        [
            ra["end_to_end"]["utility_regret"] - rb["end_to_end"]["utility_regret"]
            for ra, rb in zip(recs_a, recs_b)
            if ra["end_to_end"]["utility_regret"] is not None
            and rb["end_to_end"]["utility_regret"] is not None
        ],
        dtype=np.float64,
    )
    reg_delta, reg_ci, reg_method = _paired_bootstrap_diff(
        regret_diffs,
        n_resamples=n_resamples,
        seed=seed,
    )

    return {
        "stratum": stratum,
        "pair": [cond_a, cond_b],
        "n_paired": len(common_ids),
        "binary_metrics": {
            "solving_rate": _mcnemar_and_ci(solve_a, solve_b, n_resamples=n_resamples, seed=seed),
            "top1_best_match_rate": _mcnemar_and_ci(top1_a, top1_b, n_resamples=n_resamples, seed=seed),
            "top1_feasibility_rate": _mcnemar_and_ci(feas_a, feas_b, n_resamples=n_resamples, seed=seed),
        },
        "continuous_metrics": {
            "mean_utility_regret": {
                "n_paired_valid": int(regret_diffs.size),
                "delta_a_minus_b": reg_delta,
                "ci_95": reg_ci,
                "ci_method": reg_method,
            },
            "plan_violation_macro_f1": _paired_bootstrap_macro_f1(
                recs_a,
                recs_b,
                n_resamples=n_resamples,
                seed=seed,
            ),
        },
        "bootstrap_config": {
            "n_resamples": n_resamples,
            "method": "BCa",
            "seed": seed,
        },
    }


def build_summary(
    case_records: Sequence[dict[str, Any]],
    *,
    dataset: str,
    split: Literal["dev", "held_out"] = "held_out",
    paired_contrasts: Sequence[tuple[ConditionName, ConditionName, str]] = DEFAULT_PAIRED_CONTRASTS,
    n_resamples: int = 10_000,
    seed: int = 42,
) -> dict[str, Any]:
    by_cond: dict[str, list[dict[str, Any]]] = {c: [] for c in CONDITIONS}
    for rec in case_records:
        cond = rec["condition"]
        if cond in by_cond:
            by_cond[cond].append(rec)

    conditions_out: dict[str, Any] = {}
    for cond in CONDITIONS:
        recs = by_cond[cond]
        if not recs:
            continue
        strata_out = {
            stratum: aggregate_stratum(_filter_stratum(recs, stratum))
            for stratum in STRATA_ORDER
        }
        conditions_out[cond] = {
            "config_id": recs[0]["config_id"],
            "oracle_intent_used": recs[0]["oracle_intent_used"],
            "strata": strata_out,
        }

    paired_out = []
    for cond_a, cond_b, stratum in paired_contrasts:
        if by_cond.get(cond_a) and by_cond.get(cond_b):
            paired_out.append(
                compare_pair(
                    cond_a,
                    cond_b,
                    by_cond[cond_a],
                    by_cond[cond_b],
                    stratum=stratum,
                    n_resamples=n_resamples,
                    seed=seed,
                )
            )

    return {
        "schema_version": SCHEMA_VERSION,
        "dataset": dataset,
        "split": split,
        "violation_codes": list(VIOLATION_CODES),
        "conditions": conditions_out,
        "paired_comparisons": paired_out,
    }


# ---------------------------------------------------------------------------
# Markdown tables & artifact writer
# ---------------------------------------------------------------------------


def _fmt_pct(val: float | None) -> str:
    return f"{val * 100:.1f}%" if val is not None else "—"


def _fmt_dec(val: float | None, digits: int = 3) -> str:
    return f"{val:.{digits}f}" if val is not None else "—"


def _fmt_pp_ci(block: Mapping[str, Any]) -> str:
    delta = block.get("delta_a_minus_b")
    ci = block.get("ci_95")
    if delta is None or ci is None:
        return "—"
    return f"{delta * 100:+.1f} pp ({ci[0] * 100:+.1f}, {ci[1] * 100:+.1f})"


def _fmt_dec_ci(block: Mapping[str, Any]) -> str:
    delta = block.get("delta_a_minus_b")
    ci = block.get("ci_95")
    if delta is None or ci is None:
        return "—"
    return f"{delta:+.3f} ({ci[0]:+.3f}, {ci[1]:+.3f})"


def _fmt_p(p: float | None) -> str:
    if p is None:
        return "—"
    return "<0.0001" if p < 1e-4 else f"{p:.4f}"


def _label_cond(cond: str) -> str:
    return "A1*" if cond == "A1" else cond


def render_markdown_tables(summary: Mapping[str, Any], *, stratum: str = "all") -> str:
    conds = summary["conditions"]
    present = [c for c in CONDITIONS if c in conds]
    lines: list[str] = []

    lines.append(f"### Table A: Core Performance Matrix (`{stratum}`)\n")
    lines.append(
        "| Condition | E2E Solve (`n_total`) | Top-1 Best (`n_total`) | Top-1 Feas (`n_comp`) | "
        "Mean Regret (`n_feas`) | Selective Acc (`n_comp`) | Coverage (`n_total`) | "
        "False Abstain (`n_clear`) | Safe Abstain (`n_ambig`) | Intent EM (`n_total`) | Viol. Macro-F1 |"
    )
    lines.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |")

    for c in present:
        s = conds[c]["strata"][stratum]
        e2e = s["end_to_end"]
        sr = s["selective_risk"]
        sf = s["subtask_fidelity"]
        intent_em = _fmt_pct(sf["intent_exact_match_rate"]) if sf else "—"
        macro_f1 = _fmt_dec(sf["plan_violation_macro_f1"]) if sf else "—"
        lines.append(
            f"| **{_label_cond(c)}** | {_fmt_pct(e2e['solving_rate'])} | "
            f"{_fmt_pct(e2e['top1_best_match_rate'])} | {_fmt_pct(e2e['top1_feasibility_rate'])} | "
            f"{_fmt_dec(e2e['mean_utility_regret'])} | {_fmt_pct(sr['selective_accuracy'])} | "
            f"{_fmt_pct(sr['automation_coverage'])} | {_fmt_pct(sr['false_abstention_rate'])} | "
            f"{_fmt_pct(sr['safe_abstention_rate'])} | {intent_em} | {macro_f1} |"
        )
    lines.append("\n*\\*A1 uses oracle form fields copied from the reference intent; compare A1 primarily on `form_representable`.*\n")

    lines.append(f"### Table B: 6-Status Outcome Ledger (`{stratum}`)\n")
    lines.append(
        "| Condition | `correct` | `incorrect_feasible` | `incorrect_clashing` | "
        "`needs_review_or_clarification` | `unsupported_input` | `technical_failure` | Total |"
    )
    lines.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |")

    for c in present:
        s = conds[c]["strata"][stratum]
        oc = s["outcome_counts"]
        n_tot = s["denominators"]["n_total"]
        lines.append(
            f"| **{_label_cond(c)}** | {oc['correct']} | {oc['incorrect_feasible']} | "
            f"{oc['incorrect_clashing']} | {oc['needs_review_or_clarification']} | "
            f"{oc['unsupported_input']} | {oc['technical_failure']} | {n_tot} |"
        )
    lines.append("")

    lines.append("### Table C: Paired Contrast Summary\n")
    lines.append(
        "| Comparison (A vs. B) | Stratum | Paired N | Δ E2E Solve Rate (95% CI) | "
        "McNemar p | Δ Top-1 Feasible (95% CI) | Δ Viol. Macro-F1 (95% CI) |"
    )
    lines.append("| :--- | :--- | :---: | :---: | :---: | :---: | :---: |")

    for pc in summary.get("paired_comparisons", []):
        a, b = pc["pair"]
        solve = pc["binary_metrics"]["solving_rate"]
        feas = pc["binary_metrics"]["top1_feasibility_rate"]
        mf1 = pc["continuous_metrics"]["plan_violation_macro_f1"]
        lines.append(
            f"| **{_label_cond(a)} vs. {_label_cond(b)}** | `{pc['stratum']}` | {pc['n_paired']} | "
            f"{_fmt_pp_ci(solve)} | {_fmt_p(solve['mcnemar_exact_p'])} | "
            f"{_fmt_pp_ci(feas)} | {_fmt_dec_ci(mf1)} |"
        )

    return "\n".join(lines) + "\n"


def write_scoring_artifacts(
    output_dir: str | Path,
    case_records: Sequence[dict[str, Any]],
    summary: Mapping[str, Any],
    *,
    table_strata: Sequence[str] = ("all", "form_representable", "full_universe", "universe_truncated_matched"),
) -> None:
    """Write case_scores.jsonl, summary.json, and tables.md into output_dir."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    with (out / "case_scores.jsonl").open("w", encoding="utf-8") as fh:
        for rec in case_records:
            fh.write(json.dumps(rec, sort_keys=False) + "\n")

    with (out / "summary.json").open("w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)

    sections = [render_markdown_tables(summary, stratum=s) for s in table_strata]
    (out / "tables.md").write_text("\n---\n\n".join(sections), encoding="utf-8")
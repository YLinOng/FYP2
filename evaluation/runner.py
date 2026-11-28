"""Fresh-environment evaluation runner for A1, A2, A3I-0, and A4.

Strict protocol separation:
  1. Adapters receive only CaseInput (plus A1's approved form fields when representable).
  2. Raw ConditionPrediction objects are flushed to predictions.jsonl before any reference is opened.
  3. Scoring opens CaseReference objects, performs matched rescoring of A2/A4 on A3I-0 truncated
     universes, and writes case_scores.jsonl, summary.json, and tables.md.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Mapping, Protocol, Sequence

from common.constants import VIOLATION_CODES
from common.paths import TRAVEL_MATRIX
from common.travel_matrix import load_travel_matrix
from evaluation.LLM_only_config import DEFAULT_A3I0_CONFIG
from evaluation.scoring import (
    CaseReference,
    ConditionName,
    ConditionPrediction,
    build_summary,
    filter_gold_references,
    score_case,
    write_scoring_artifacts,
)


# ---------------------------------------------------------------------------
# Public case payload (safe to pass to adapters) & adapter interface
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CaseInput:
    """Inference-only view of one benchmark case (no reference labels or utilities)."""

    case_id: str
    request_text: str
    scenario_clock_iso: str
    candidate_slots: tuple[Mapping[str, Any], ...]
    vendor_opening_hours: Mapping[str, Any]
    shop_catalogue: Mapping[str, Any]
    travel_matrix: Mapping[str, Mapping[str, Mapping[str, float]]] = field(default_factory=dict)


class ConditionAdapter(Protocol):
    """Interface implemented by A1, A2, A3I-0, and A4 adapters."""

    condition: ConditionName
    config_id: str

    def config_hash(self) -> str: ...

    def run_case(
        self,
        case_input: CaseInput,
        *,
        a1_form_fields: Mapping[str, Any] | None = None,
    ) -> ConditionPrediction: ...


# ---------------------------------------------------------------------------
# Dataset loading (splits inference inputs from held-out references)
# ---------------------------------------------------------------------------


def load_benchmark_pack(
    cases_path: str | Path,
    *,
    allowed_gold_statuses: Sequence[str] | None = ("approved", "gold"),
    travel_matrix: Mapping[str, Mapping[str, Mapping[str, float]]] | None = None,
) -> tuple[list[CaseInput], dict[str, CaseReference], dict[str, Mapping[str, Any] | None]]:
    """Load cases JSON and separate inference inputs from scoring references.

    ``travel_matrix`` (from common.travel_matrix.load_travel_matrix) is attached to every
    case input; the snapshot world is shared, so one matrix serves all cases.

    Returns:
      - case_inputs: ordered inference inputs (safe for all adapters)
      - references:  case_id -> CaseReference (opened only in score_run)
      - a1_forms:    case_id -> form fields dict if representable, else None (A1-only exception)
    """
    raw = json.loads(Path(cases_path).read_text(encoding="utf-8"))
    raw_cases = raw["cases"] if isinstance(raw, dict) and "cases" in raw else raw

    all_refs: list[CaseReference] = []
    inputs_by_id: dict[str, CaseInput] = {}
    a1_forms: dict[str, Mapping[str, Any] | None] = {}

    for item in raw_cases:
        cid = str(item["case_id"])
        ref_raw = item["reference"]

        plan_violations = {
            str(pid): frozenset(codes)
            for pid, codes in ref_raw["plan_violations"].items()
        }
        feasible_utilities = {
            str(pid): float(util)
            for pid, util in ref_raw["feasible_utilities"].items()
        }
        raw_tb = ref_raw.get("plan_tie_breakers", {})
        plan_tie_breakers = {
            str(pid): (float(tb[0]), str(tb[1]), tuple(str(s) for s in tb[2]))
            for pid, tb in raw_tb.items()
        }

        form_rep = bool(item.get("form_representable", True))
        ref = CaseReference(
            case_id=cid,
            canonical_intent=ref_raw["canonical_intent"],
            form_representable=form_rep,
            is_ambiguous=bool(item.get("is_ambiguous", False)),
            plan_violations=plan_violations,
            feasible_utilities=feasible_utilities,
            ref_best_plan_id=ref_raw.get("ref_best_plan_id"),
            plan_tie_breakers=plan_tie_breakers,
            gold_status=item.get("gold_status"),
        )
        all_refs.append(ref)

        inputs_by_id[cid] = CaseInput(
            case_id=cid,
            request_text=str(item["request_text"]),
            scenario_clock_iso=str(item.get("scenario_clock_iso", "2025-07-15T09:00:00+08:00")),
            candidate_slots=tuple(item.get("candidate_slots", ())),
            vendor_opening_hours=item.get("vendor_opening_hours", {}),
            shop_catalogue=item.get("shop_catalogue", {}),
            travel_matrix=travel_matrix or {},
        )
        # Approved A1-only exception: copy form fields strictly when representable
        a1_forms[cid] = ref_raw["canonical_intent"] if form_rep else None

    kept_refs = filter_gold_references(all_refs, allowed_gold_statuses=allowed_gold_statuses)
    refs_by_id = {r.case_id: r for r in kept_refs}
    ordered_inputs = [inputs_by_id[r.case_id] for r in kept_refs]
    filtered_a1_forms = {r.case_id: a1_forms[r.case_id] for r in kept_refs}
    return ordered_inputs, refs_by_id, filtered_a1_forms


# ---------------------------------------------------------------------------
# Predictions persistence
# ---------------------------------------------------------------------------


def save_predictions(path: str | Path, predictions: Sequence[ConditionPrediction]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as fh:
        for pred in predictions:
            fh.write(json.dumps(pred.to_dict(), sort_keys=False) + "\n")


def load_predictions(path: str | Path) -> list[ConditionPrediction]:
    preds: list[ConditionPrediction] = []
    with Path(path).open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                preds.append(ConditionPrediction.from_dict(json.loads(line)))
    return preds


# ---------------------------------------------------------------------------
# Scoring orchestration (including matched A3I-0 truncated rescoring)
# ---------------------------------------------------------------------------


def score_run(
    predictions: Sequence[ConditionPrediction],
    references: Mapping[str, CaseReference],
    *,
    output_dir: str | Path,
    dataset: str,
    split: Literal["dev", "held_out"] = "held_out",
    n_resamples: int = 10_000,
    seed: int = 42,
) -> dict[str, Any]:
    """Score predictions against references and write case_scores.jsonl, summary.json, tables.md."""
    case_records: list[dict[str, Any]] = []
    preds_by_cond_case: dict[tuple[str, str], ConditionPrediction] = {}

    # 1. Primary scoring pass across all conditions
    for pred in predictions:
        ref = references.get(pred.case_id)
        if ref is None:
            continue
        preds_by_cond_case[(pred.condition, pred.case_id)] = pred
        case_records.append(
            score_case(
                ref,
                pred,
                split=split,
                record_scope="primary",
            )
        )

    # 2. Matched rescoring of A2 and A4 on A3I-0's exact trimmed universe (no re-inference)
    for (cond, cid), a3_pred in preds_by_cond_case.items():
        if cond != "A3I-0" or a3_pred.universe_status != "universe_truncated":
            continue
        if not a3_pred.presented_plan_ids:
            continue
        ref = references[cid]
        trimmed_ids = sorted(a3_pred.presented_plan_ids)
        for target_cond in ("A2", "A4"):
            target_pred = preds_by_cond_case.get((target_cond, cid))
            if target_pred is None:
                continue
            case_records.append(
                score_case(
                    ref,
                    target_pred,
                    split=split,
                    record_scope="matched_a3i0",
                    matched_plan_ids=trimmed_ids,
                    universe_status_override="universe_truncated",
                )
            )

    summary = build_summary(
        case_records,
        dataset=dataset,
        split=split,
        n_resamples=n_resamples,
        seed=seed,
    )
    write_scoring_artifacts(output_dir, case_records, summary)
    return summary


# ---------------------------------------------------------------------------
# Full execution entry point
# ---------------------------------------------------------------------------


def run_evaluation(
    *,
    cases_path: str | Path,
    output_dir: str | Path,
    adapters: Sequence[ConditionAdapter],
    dataset: str = "iars-fresh-v1",
    split: Literal["dev", "held_out"] = "held_out",
    allowed_gold_statuses: Sequence[str] | None = ("approved", "gold"),
    n_resamples: int = 10_000,
    seed: int = 42,
    travel_matrix_path: str | Path = TRAVEL_MATRIX,
) -> dict[str, Any]:
    """Execute adapters, persist manifest + raw predictions, then score."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    travel_matrix, travel_matrix_provenance = load_travel_matrix(travel_matrix_path)
    case_inputs, references, a1_forms = load_benchmark_pack(
        cases_path,
        allowed_gold_statuses=allowed_gold_statuses,
        travel_matrix=travel_matrix,
    )

    manifest = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "dataset": dataset,
        "split": split,
        "cases_path": str(cases_path),
        "n_cases": len(case_inputs),
        "allowed_gold_statuses": list(allowed_gold_statuses) if allowed_gold_statuses is not None else None,
        "violation_codes": list(VIOLATION_CODES),
        "travel_matrix": travel_matrix_provenance,
        "a3i0_default_config": DEFAULT_A3I0_CONFIG.to_manifest_dict(),
        "adapters": [
            {
                "condition": a.condition,
                "config_id": a.config_id,
                "config_hash": a.config_hash(),
            }
            for a in adapters
        ],
    }
    (out / "run_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    # Inference phase: references are never touched here
    predictions: list[ConditionPrediction] = []
    for adapter in adapters:
        for case_in in case_inputs:
            form_arg = a1_forms[case_in.case_id] if adapter.condition == "A1" else None
            try:
                if adapter.condition == "A1" and form_arg is None:
                    pred = ConditionPrediction(
                        case_id=case_in.case_id,
                        condition="A1",
                        config_id=adapter.config_id,
                        status="no_form_representation",
                        status_reason="midnight_or_unrepresentable_form",
                        oracle_intent_used=True,
                    )
                else:
                    pred = adapter.run_case(case_in, a1_form_fields=form_arg)
            except Exception as exc:
                pred = ConditionPrediction(
                    case_id=case_in.case_id,
                    condition=adapter.condition,
                    config_id=adapter.config_id,
                    status="adapter_error",
                    status_reason=f"{type(exc).__name__}: {exc}",
                    oracle_intent_used=(adapter.condition == "A1"),
                )
            predictions.append(pred)

    save_predictions(out / "predictions.jsonl", predictions)

    # Scoring phase: references opened only after all inference is saved
    return score_run(
        predictions,
        references,
        output_dir=out,
        dataset=dataset,
        split=split,
        n_resamples=n_resamples,
        seed=seed,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Score saved predictions.jsonl without re-running inference.")
    parser.add_argument("--cases", required=True, help="Path to benchmark cases JSON.")
    parser.add_argument("--rescore-from", required=True, help="Path to saved predictions.jsonl.")
    parser.add_argument("--out", required=True, help="Output directory for scoring artifacts.")
    parser.add_argument("--dataset", default="iars-fresh-v1")
    parser.add_argument("--split", choices=("dev", "held_out"), default="held_out")
    parser.add_argument("--resamples", type=int, default=10_000)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    _, references, _ = load_benchmark_pack(args.cases)
    predictions = load_predictions(args.rescore_from)
    score_run(
        predictions,
        references,
        output_dir=args.out,
        dataset=args.dataset,
        split=args.split,
        n_resamples=args.resamples,
        seed=args.seed,
    )


if __name__ == "__main__":
    main()
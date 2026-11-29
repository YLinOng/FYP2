"""Fresh-environment evaluation runner for A1, A2, A3I-0, and A4.

Strict protocol separation:
  1. Adapters receive only CaseInput (plus A1's approved form fields when representable).
  2. Each raw ConditionPrediction is appended to predictions.jsonl (flushed and synced) as soon as its
     case finishes, so a stopped run keeps its results; no reference is opened until all are saved.
     An existing predictions.jsonl is never overwritten.
  3. Scoring opens CaseReference objects, performs matched rescoring of A2/A4 on A3I-0 truncated
     universes, and writes case_scores.jsonl, summary.json, and tables.md.
"""

from __future__ import annotations

import argparse
import json
import os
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


class GeminiQuotaExhausted(RuntimeError):
    """A Gemini call still got HTTP 429 after its retries.

    Raised by the A4 fallback and A3I-0 instead of degrading or returning a failure, and never
    turned into a prediction by _run_one: the run stops, the case is not saved, and the run can
    be resumed later. Without this, A4 would silently run grammar-only (that is, as A2).
    """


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
    resume: bool = False,
) -> dict[str, Any]:
    """Execute adapters, persist manifest + raw predictions, then score.

    Without ``resume`` the output folder must not hold a run already: an existing
    run_manifest.json or predictions.jsonl is never overwritten. With ``resume=True`` an
    interrupted run in the same folder continues: its saved predictions are kept and only the
    missing (condition, case) pairs run. Resume is refused unless the saved manifest matches this
    run (cases, travel matrix, conditions and config hashes); each resume is logged to
    resume_log.jsonl. Saved predictions are never re-run, including technical failures.
    """
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    manifest_path, pred_path = out / "run_manifest.json", out / "predictions.jsonl"
    if not resume and (manifest_path.exists() or pred_path.exists()):
        raise FileExistsError(f"{out} already holds a run; use resume=True to continue it, or a new folder")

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
    predictions: list[ConditionPrediction] = []
    if resume and pred_path.exists() and not manifest_path.exists():
        raise ValueError(f"Cannot resume {out}: predictions.jsonl has no run_manifest.json to check it against")
    if resume and manifest_path.exists():
        saved = json.loads(manifest_path.read_text(encoding="utf-8"))
        differs = sorted(k for k in set(saved) | set(manifest)
                         if k != "timestamp_utc" and saved.get(k) != manifest.get(k))
        if differs:
            raise ValueError(f"Cannot resume {out}: the saved run differs in {', '.join(differs)}")
        try:
            predictions = load_predictions(pred_path) if pred_path.exists() else []
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            raise ValueError(f"Cannot resume {out}: predictions.jsonl has an unreadable line ({exc}); "
                             "it was probably cut off by a hard stop and must be checked by hand") from None
        known = {(a.condition, c.case_id) for a in adapters for c in case_inputs}
        stray = [(p.condition, p.case_id) for p in predictions if (p.condition, p.case_id) not in known]
        if stray:
            raise ValueError(f"Cannot resume {out}: saved predictions not in this run, e.g. {stray[:3]}")
        with (out / "resume_log.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps({"timestamp_utc": datetime.now(timezone.utc).isoformat(),
                                  "kept_predictions": len(predictions),
                                  "remaining": len(known) - len(predictions)}) + "\n")
    else:
        with manifest_path.open("x", encoding="utf-8") as fh:  # never overwrite a run's manifest
            fh.write(json.dumps(manifest, indent=2))
    done = {(p.condition, p.case_id) for p in predictions}

    # Inference phase: references are never touched here. Each prediction is appended to
    # predictions.jsonl as soon as its case finishes, so a stopped or crashed run keeps every
    # (paid) result so far; a resumed run appends to it.
    with pred_path.open("a" if resume else "x", encoding="utf-8") as pred_file:
        for adapter in adapters:
            for case_in in case_inputs:
                if (adapter.condition, case_in.case_id) in done:
                    continue
                pred = _run_one(adapter, case_in, a1_forms)
                predictions.append(pred)
                pred_file.write(json.dumps(pred.to_dict(), sort_keys=False) + "\n")
                pred_file.flush()
                os.fsync(pred_file.fileno())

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


def _run_one(
    adapter: ConditionAdapter,
    case_in: CaseInput,
    a1_forms: Mapping[str, Mapping[str, Any] | None],
) -> ConditionPrediction:
    """Run one (condition, case); an adapter exception becomes an adapter_error prediction.

    GeminiQuotaExhausted is the exception: it propagates and stops the run unsaved.
    """
    form_arg = a1_forms[case_in.case_id] if adapter.condition == "A1" else None
    try:
        if adapter.condition == "A1" and form_arg is None:
            return ConditionPrediction(
                case_id=case_in.case_id,
                condition="A1",
                config_id=adapter.config_id,
                status="no_form_representation",
                status_reason="midnight_or_unrepresentable_form",
                oracle_intent_used=True,
            )
        return adapter.run_case(case_in, a1_form_fields=form_arg)
    except GeminiQuotaExhausted:
        raise
    except Exception as exc:
        return ConditionPrediction(
            case_id=case_in.case_id,
            condition=adapter.condition,
            config_id=adapter.config_id,
            status="adapter_error",
            status_reason=f"{type(exc).__name__}: {exc}",
            oracle_intent_used=(adapter.condition == "A1"),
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
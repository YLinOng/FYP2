"""Completing an ambiguous case (one that needs review or clarification) is never scored correct."""

from evaluation.scoring import CaseReference, ConditionPrediction, score_case

# Like dev_S5_001: "at 3" needs review, so the reference has no candidate plans
AMBIGUOUS_REF = CaseReference(
    case_id="dev_S5_001",
    canonical_intent={"services": ["Badminton", "Swimming"], "date": "2025-07-16"},
    form_representable=False,
    is_ambiguous=True,
    plan_violations={},
    feasible_utilities={},
    ref_best_plan_id=None,
)


def _pred(status: str, **kw) -> ConditionPrediction:
    return ConditionPrediction(case_id="dev_S5_001", condition="A4", config_id="a4", status=status, **kw)


def test_completed_ambiguous_case_with_no_plan_is_wrong():
    pred = _pred("completed", extracted_intent={"services": ["Badminton", "Swimming"], "date": "2025-07-16",
                                                "time": "15:00"}, predicted_plan_violations={})
    rec = score_case(AMBIGUOUS_REF, pred, split="dev")
    assert rec["outcome"] == "incorrect_clashing"
    assert rec["outcome_reason"] == "completed_ambiguous_case"
    assert rec["end_to_end"]["strict_correct"] is False
    assert rec["selective_risk"]["completed"] is True
    assert rec["selective_risk"]["safe_abstention"] is False
    assert rec["subtask_fidelity"] is not None


def test_abstaining_on_ambiguous_case_is_still_safe():
    rec = score_case(AMBIGUOUS_REF, _pred("needs_review", status_reason="tentative:time"), split="dev")
    assert rec["outcome"] == "needs_review_or_clarification"
    assert rec["selective_risk"]["safe_abstention"] is True

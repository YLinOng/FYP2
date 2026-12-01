"""A3I-0's request_status ends a run in clarification or review before any plan is used."""

import pytest

from evaluation.adapter import A3I0Adapter, AttemptJournal
from evaluation.LLM_only_config import A3I0_RESPONSE_SCHEMA, A3I0_SYSTEM_PROMPT
from evaluation.scoring import CaseReference, score_case

PLANS = {0: "s1|s2", 1: "s1|s3"}
INTENT = {"services": ["Gym", "Hair"], "date": "2025-07-16", "time": {"start": "12:00", "end": "17:00"},
          "order": None, "budget": None, "distance": None}


@pytest.fixture
def adapter(tmp_path):
    return A3I0Adapter(journal=AttemptJournal(tmp_path / "j.jsonl"))


def _validate(adapter, **args):
    return adapter._validate_and_build_prediction(
        case_id="c1", args=args, index_to_plan_id=PLANS, universe_status="full")


def test_schema_and_prompt_name_the_three_statuses():
    status = A3I0_RESPONSE_SCHEMA["properties"]["request_status"]
    assert status["enum"] == ["complete", "needs_clarification", "needs_review"]
    assert "request_status" in A3I0_RESPONSE_SCHEMA["required"]
    for value in status["enum"]:
        assert f"`{value}`" in A3I0_SYSTEM_PROMPT


@pytest.mark.parametrize("model_status, expected", [
    ("needs_clarification", "clarification"),
    ("needs_review", "needs_review"),
])
def test_non_complete_status_stops_without_reading_plans(adapter, model_status, expected):
    # Plan lists are ignored (here they are even incomplete) once the model says it cannot proceed
    pred = _validate(adapter, request_status=model_status, status_reason="time is vague",
                     intent=INTENT, feasible_ranked_indices=[], clashing_plans=[])
    assert pred.status == expected
    assert pred.status_reason == f"model_{model_status}: time is vague"
    assert pred.extracted_intent == INTENT
    assert pred.selected_plan_id is None


def test_complete_status_still_needs_every_plan(adapter):
    with pytest.raises(ValueError, match="Missing 1 plan"):
        _validate(adapter, request_status="complete", status_reason=None, intent=INTENT,
                  feasible_ranked_indices=[0], clashing_plans=[])
    pred = _validate(adapter, request_status="complete", status_reason=None, intent=INTENT,
                     feasible_ranked_indices=[0], clashing_plans=[{"plan_index": 1, "violations": ["budget"]}])
    assert pred.status == "completed" and pred.selected_plan_id == "s1|s2"


@pytest.mark.parametrize("bad", [None, "", "unclear", "COMPLETE"])
def test_missing_or_unknown_status_is_a_validation_error(adapter, bad):
    with pytest.raises(ValueError, match="request_status"):
        _validate(adapter, request_status=bad, status_reason=None, intent=INTENT,
                  feasible_ranked_indices=[0, 1], clashing_plans=[])


def test_complete_with_missing_date_is_still_clarification(adapter):
    pred = _validate(adapter, request_status="complete", status_reason=None, intent={**INTENT, "date": None},
                     feasible_ranked_indices=[0, 1], clashing_plans=[])
    assert pred.status == "clarification"


def test_review_status_is_scored_as_an_abstention(adapter):
    pred = _validate(adapter, request_status="needs_review", status_reason="vague time", intent=INTENT,
                     feasible_ranked_indices=[], clashing_plans=[])
    ref = CaseReference(case_id="c1", canonical_intent=INTENT, plan_violations={"s1|s2": frozenset()},
                        feasible_utilities={"s1|s2": 0.5}, ref_best_plan_id="s1|s2",
                        is_ambiguous=True, form_representable=False)
    record = score_case(ref, pred, split="dev", record_scope="primary")
    assert record["outcome"] == "needs_review_or_clarification"
    assert record["selective_risk"]["safe_abstention"] is True


# --- Cases with no candidate slots still reach the model --------------------

import json  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from evaluation import adapter as adapter_mod  # noqa: E402
from evaluation.adapter import A3I0_TOOL_NAME  # noqa: E402
from evaluation.runner import CaseInput  # noqa: E402


def test_payload_with_no_slots_has_no_plans():
    case = CaseInput(case_id="c1", request_text="facial and gym", scenario_clock_iso="2025-07-15T09:00:00+08:00",
                     candidate_slots=(), vendor_opening_hours={}, shop_catalogue={})
    payload, index_to_plan_id = A3I0Adapter._build_user_payload(case, {}, [])
    assert index_to_plan_id == {}
    assert json.loads(payload)["numbered_plans"] == []


def _run_no_slots(monkeypatch, tmp_path, tool_args):
    calls = []

    class Models:
        def count_tokens(self, *, model, contents):
            return SimpleNamespace(total_tokens=100)

        def generate_content(self, *, model, contents, config):
            calls.append(json.loads(contents))
            usage = SimpleNamespace(prompt_token_count=1, candidates_token_count=1, thoughts_token_count=1)
            return SimpleNamespace(function_calls=[SimpleNamespace(name=A3I0_TOOL_NAME, args=tool_args)],
                                   usage_metadata=usage)

    monkeypatch.setattr(adapter_mod, "_make_genai_client", lambda *a, **k: SimpleNamespace(models=Models()))
    adapter = A3I0Adapter(journal=AttemptJournal(tmp_path / "j.jsonl"))
    case = CaseInput(case_id="c1", request_text="facial and gym", scenario_clock_iso="2025-07-15T09:00:00+08:00",
                     candidate_slots=(), vendor_opening_hours={}, shop_catalogue={})
    return adapter.run_case(case), calls


def test_no_slot_case_is_sent_and_can_end_in_clarification(monkeypatch, tmp_path):
    pred, calls = _run_no_slots(monkeypatch, tmp_path, {
        "request_status": "needs_clarification", "status_reason": "no date", "intent": {**INTENT, "date": None},
        "feasible_ranked_indices": [], "clashing_plans": []})
    assert len(calls) == 1 and calls[0]["numbered_plans"] == []
    assert pred.status == "clarification"
    assert pred.presented_plan_ids == frozenset()


def test_no_slot_case_marked_complete_has_no_plan(monkeypatch, tmp_path):
    pred, _ = _run_no_slots(monkeypatch, tmp_path, {
        "request_status": "complete", "status_reason": None, "intent": INTENT,
        "feasible_ranked_indices": [], "clashing_plans": []})
    assert pred.status == "completed" and pred.selected_plan_id is None


# --- A failed token count is a technical failure, not an overflow ------------

from evaluation.run_conditions import _gemini_check  # noqa: E402


def _run_with_count(monkeypatch, tmp_path, count_tokens):
    generated = []

    class Models:
        def count_tokens(self, *, model, contents):
            return count_tokens()

        def generate_content(self, *, model, contents, config):
            generated.append(contents)
            raise AssertionError("generate must not run when the count did not succeed")

    monkeypatch.setattr(adapter_mod, "_make_genai_client", lambda *a, **k: SimpleNamespace(models=Models()))
    journal = tmp_path / "j.jsonl"
    adapter = A3I0Adapter(journal=AttemptJournal(journal))
    case = CaseInput(case_id="c1", request_text="facial and gym", scenario_clock_iso="2025-07-15T09:00:00+08:00",
                     candidate_slots=(), vendor_opening_hours={}, shop_catalogue={})
    return adapter.run_case(case), journal, generated


def test_count_tokens_network_error_is_unavailable_and_flagged(monkeypatch, tmp_path):
    def fail():
        raise ConnectionError("getaddrinfo failed")

    pred, journal, generated = _run_with_count(monkeypatch, tmp_path, fail)
    assert pred.status == "unavailable"
    assert pred.status_reason == "count_tokens ConnectionError: getaddrinfo failed"
    assert generated == []
    assert _gemini_check(journal)["not_ok"] == ["A3I-0 c1: unavailable"]


def test_count_tokens_timeout_is_timeout(monkeypatch, tmp_path):
    def slow():
        raise TimeoutError("read timed out")

    pred, journal, _ = _run_with_count(monkeypatch, tmp_path, slow)
    assert pred.status == "timeout"
    assert _gemini_check(journal)["not_ok"] == ["A3I-0 c1: timeout"]


def test_real_overflow_is_still_context_cannot_fit(monkeypatch, tmp_path):
    pred, journal, generated = _run_with_count(monkeypatch, tmp_path, lambda: SimpleNamespace(total_tokens=10**6))
    assert pred.status == "unavailable" and pred.status_reason == "context_cannot_fit"
    assert generated == []
    assert _gemini_check(journal)["not_ok"] == ["A3I-0 c1: context_cannot_fit"]

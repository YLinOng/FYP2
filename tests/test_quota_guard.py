"""A 429 left after retries stops the run instead of letting A4 run grammar-only or A3I-0 fail."""

import json
from types import SimpleNamespace

import pytest
from google.genai import errors

from common.paths import OPTION_A
from evaluation import adapter as adapter_mod
from evaluation.adapter import A4FallbackConfig, AttemptJournal, GeminiMeaningFallback
from evaluation.runner import GeminiQuotaExhausted, _run_one, run_evaluation
from evaluation.scoring import ConditionPrediction

PACK = OPTION_A / "pack" / "option-a-pack-v3" / "dev_40_pack.json"


def _api_error(code):
    cls = errors.ServerError if code >= 500 else errors.ClientError
    return cls(code, {"error": {"code": code, "message": "test", "status": "TEST"}})


@pytest.fixture
def failing_client(monkeypatch):
    """Every generate_content call raises the APIError code set on the returned holder."""
    holder = SimpleNamespace(code=429)

    def generate_content(**_):
        raise _api_error(holder.code)

    client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    monkeypatch.setattr(adapter_mod, "_make_genai_client", lambda *a, **k: client)
    monkeypatch.setattr(adapter_mod, "_pace_genai_call", lambda *a, **k: None)
    monkeypatch.setattr(adapter_mod.time, "sleep", lambda s: None)
    return holder


def _propose(fallback):
    return fallback.propose(case_id="c1", request_text="hair tomorrow", scenario_clock_iso="2025-07-15T09:00:00+08:00",
                            locked_facts={}, unresolved_spans=["x"], shop_names=[])


def test_a4_fallback_stops_on_quota(tmp_path, failing_client):
    journal = AttemptJournal(tmp_path / "model_attempts.jsonl")
    fallback = GeminiMeaningFallback(config=A4FallbackConfig(max_transport_retries=1), journal=journal, api_key="k")
    with pytest.raises(GeminiQuotaExhausted):
        _propose(fallback)
    rows = [json.loads(line) for line in journal.path.read_text(encoding="utf-8").splitlines()]
    assert [r["status"] for r in rows] == ["transient_retry", "quota_exhausted"]


def test_a4_fallback_still_degrades_on_server_error(tmp_path, failing_client):
    failing_client.code = 503
    journal = AttemptJournal(tmp_path / "model_attempts.jsonl")
    fallback = GeminiMeaningFallback(config=A4FallbackConfig(max_transport_retries=1), journal=journal, api_key="k")
    assert _propose(fallback) is None


class _QuotaAfter:
    """Fake condition: answers `n` cases, then hits the quota."""

    condition = "A4"
    config_id = "fake-quota"

    def __init__(self, n):
        self.n, self.seen = n, 0

    def config_hash(self):
        return "0" * 64

    def run_case(self, case_input, *, a1_form_fields=None):
        if self.seen >= self.n:
            raise GeminiQuotaExhausted("quota")
        self.seen += 1
        return ConditionPrediction(case_id=case_input.case_id, condition=self.condition, config_id=self.config_id,
                                   status="needs_review", status_reason="fake")


def test_run_one_lets_quota_through():
    case = SimpleNamespace(case_id="c1")
    with pytest.raises(GeminiQuotaExhausted):
        _run_one(_QuotaAfter(0), case, {})


def test_quota_stops_the_run_unsaved_and_resume_continues(tmp_path):
    with pytest.raises(GeminiQuotaExhausted):
        run_evaluation(cases_path=PACK, output_dir=tmp_path, adapters=[_QuotaAfter(2)], split="dev", n_resamples=10)
    saved = (tmp_path / "predictions.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(saved) == 2  # the case that hit the quota is not saved
    run_evaluation(cases_path=PACK, output_dir=tmp_path, adapters=[_QuotaAfter(100)], split="dev",
                   n_resamples=10, resume=True)
    saved = (tmp_path / "predictions.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(saved) == 40

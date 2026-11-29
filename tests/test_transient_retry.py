"""Transient Gemini errors are retried inside one shared per-case deadline."""

import json
import time
from types import SimpleNamespace

import pytest
from google.genai import errors

from evaluation import adapter as adapter_mod
from evaluation.adapter import A3I0_TOOL_NAME, A3I0Adapter, AttemptJournal, _call_with_transient_retry
from evaluation.LLM_only_config import A3I0Config
from evaluation.runner import CaseInput
from evaluation.scoring import ConditionPrediction


def _api_error(code: int) -> errors.APIError:
    cls = errors.ServerError if code >= 500 else errors.ClientError
    return cls(code, {"error": {"code": code, "message": "test", "status": "TEST"}})


@pytest.fixture
def no_sleep(monkeypatch):
    slept: list[float] = []
    monkeypatch.setattr(adapter_mod.time, "sleep", slept.append)
    return slept


def _flaky(codes):
    """A callable that raises an APIError for each code in turn, then returns 'ok'."""
    pending = list(codes)

    def fn():
        if pending:
            raise _api_error(pending.pop(0))
        return "ok"

    return fn


@pytest.mark.parametrize("code", [429, 500, 502, 503, 504])
def test_transient_codes_are_retried(no_sleep, code):
    result, retries = _call_with_transient_retry(_flaky([code, code]), deadline_monotonic=time.monotonic() + 600)
    assert (result, retries) == ("ok", 2)
    assert len(no_sleep) == 2


@pytest.mark.parametrize("code", [400, 401, 403, 404])
def test_other_codes_raise_at_once(no_sleep, code):
    with pytest.raises(errors.APIError):
        _call_with_transient_retry(_flaky([code]), deadline_monotonic=time.monotonic() + 600)
    assert no_sleep == []


def test_retries_stop_at_the_limit(no_sleep):
    with pytest.raises(errors.APIError):
        _call_with_transient_retry(_flaky([503] * 10), deadline_monotonic=time.monotonic() + 600,
                                   max_transport_retries=4)
    assert len(no_sleep) == 4


def test_backoff_doubles_and_is_capped(no_sleep):
    _call_with_transient_retry(_flaky([503] * 5), deadline_monotonic=time.monotonic() + 600,
                               max_transport_retries=5, base_delay_seconds=2.0, max_delay_seconds=10.0)
    # base 2, 4, 8, 10, 10 plus up to 1 s jitter each
    for slept, base in zip(no_sleep, [2, 4, 8, 10, 10]):
        assert base <= slept <= base + 1.0


def test_no_retry_when_the_deadline_is_nearly_up(no_sleep):
    with pytest.raises(errors.APIError):
        _call_with_transient_retry(_flaky([503]), deadline_monotonic=time.monotonic() + 0.5)
    assert no_sleep == []


def test_no_retry_when_the_backoff_would_leave_under_10s(no_sleep):
    # 25 s left, but a 20 s backoff would leave only about 5 s for the next call
    deadline = time.monotonic() + 25.0
    with pytest.raises(errors.APIError):
        _call_with_transient_retry(_flaky([503]), deadline_monotonic=deadline, base_delay_seconds=20.0)
    assert no_sleep == []


def test_retry_sleeps_the_full_backoff_when_10s_would_remain(no_sleep):
    # 40 s left: a 20-21 s backoff still leaves at least 10 s for the next call
    deadline = time.monotonic() + 40.0
    result, retries = _call_with_transient_retry(_flaky([503]), deadline_monotonic=deadline, base_delay_seconds=20.0)
    assert (result, retries) == ("ok", 1)
    assert 20.0 <= no_sleep[0] <= 21.0


# --- A3I-0 adapter wiring ----------------------------------------------------


class _FakeModels:
    def __init__(self, codes):
        self.pending = list(codes)
        self.timeouts_ms: list[int] = []

    def generate_content(self, *, model, contents, config):
        self.timeouts_ms.append(config.http_options.timeout)
        if self.pending:
            raise _api_error(self.pending.pop(0))
        call = SimpleNamespace(name=A3I0_TOOL_NAME, args={"intent": {}})
        usage = SimpleNamespace(prompt_token_count=10, candidates_token_count=5, thoughts_token_count=7)
        return SimpleNamespace(function_calls=[call], usage_metadata=usage)


def _run(monkeypatch, tmp_path, codes, config=A3I0Config()):
    models = _FakeModels(codes)
    monkeypatch.setattr(adapter_mod, "_make_genai_client", lambda *a, **k: SimpleNamespace(models=models))
    monkeypatch.setattr(A3I0Adapter, "_fit_pools_to_token_budget",
                        lambda self, case_input, pools: ("payload", {0: "plan-0"}, "full"))
    done = ConditionPrediction(case_id="c1", condition="A3I-0", config_id=config.config_id, status="completed")
    monkeypatch.setattr(A3I0Adapter, "_validate_and_build_prediction", lambda self, **kw: done)
    journal_path = tmp_path / "model_attempts.jsonl"
    adapter = A3I0Adapter(journal=AttemptJournal(journal_path), config=config)
    case = CaseInput(case_id="c1", request_text="gym", scenario_clock_iso="2025-07-15T09:00:00+08:00",
                     candidate_slots=({"service": "Gym", "slot_id": "s1", "start": "10:00"},),
                     vendor_opening_hours={}, shop_catalogue={})
    pred = adapter.run_case(case)
    rows = [json.loads(line) for line in journal_path.read_text(encoding="utf-8").splitlines()]
    return pred, rows, models


def test_adapter_retries_a_503_and_logs_each_one(monkeypatch, tmp_path, no_sleep):
    pred, rows, models = _run(monkeypatch, tmp_path, [503, 503])
    assert pred.status == "completed"
    assert [r["status"] for r in rows] == ["transient_retry", "transient_retry", "ok"]
    assert [r["http_code"] for r in rows[:2]] == [503, 503]
    assert rows[-1]["transport_retries"] == 2
    assert len(models.timeouts_ms) == 3


def test_adapter_call_timeouts_come_from_one_case_deadline(monkeypatch, tmp_path, no_sleep):
    _, _, models = _run(monkeypatch, tmp_path, [503, 503], config=A3I0Config(deadline_seconds=60))
    assert all(t <= 60_000 for t in models.timeouts_ms)
    assert models.timeouts_ms == sorted(models.timeouts_ms, reverse=True)


def test_adapter_gives_up_as_unavailable_after_the_retry_limit(monkeypatch, tmp_path, no_sleep):
    pred, rows, models = _run(monkeypatch, tmp_path, [503] * 10, config=A3I0Config(max_transport_retries=2))
    assert pred.status == "unavailable"
    assert [r["status"] for r in rows] == ["transient_retry", "transient_retry", "unavailable"]
    assert len(models.timeouts_ms) == 3


def test_retry_settings_change_the_config_hash():
    assert A3I0Config().config_hash() != A3I0Config(max_transport_retries=0).config_hash()


# --- 10 s Gemini deadline floor ----------------------------------------------


def test_adapter_never_calls_with_less_than_10s_left(monkeypatch, tmp_path, no_sleep):
    pred, rows, models = _run(monkeypatch, tmp_path, [], config=A3I0Config(deadline_seconds=5))
    assert pred.status == "timeout"
    assert models.timeouts_ms == []
    assert [r["status"] for r in rows] == ["timeout"]


def test_adapter_call_timeouts_are_at_least_10s(monkeypatch, tmp_path, no_sleep):
    _, _, models = _run(monkeypatch, tmp_path, [503, 503], config=A3I0Config(deadline_seconds=60))
    assert models.timeouts_ms and all(t >= 10_000 for t in models.timeouts_ms)


def test_client_timeout_is_clamped_to_10s():
    client = adapter_mod._make_genai_client("test-key", timeout_seconds=2)
    assert client._api_client._http_options.timeout == 10_000

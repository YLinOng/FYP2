"""Pipeline review-gate checks: past date and the three-service cap."""

from engine.pipeline import MAX_SERVICES, StatelessIARSEngine
from evaluation.runner import CaseInput

CLOCK = "2025-07-15T09:00:00+08:00"  # Tuesday


class _Fallback:
    def __init__(self, proposals):
        self.proposals = proposals

    def propose(self, **_):
        return self.proposals


def _run(text, fallback=None):
    case = CaseInput(case_id="t", request_text=text, scenario_clock_iso=CLOCK,
                     candidate_slots=(), vendor_opening_hours={}, shop_catalogue={})
    return StatelessIARSEngine().parse_and_plan_snapshot(case, fallback=fallback)


def test_past_date_needs_clarification():
    result = _run("facial and nail on 10 July between 1pm and 5pm")
    assert (result.status, result.status_reason) == ("clarification", "past_date")


def test_yesterday_is_past():
    assert _run("hair yesterday 1pm-5pm").status_reason == "past_date"


def test_today_is_not_past():
    result = _run("hair today 1pm-5pm")
    assert result.status_reason != "past_date"


def test_fallback_past_date_is_also_rejected():
    result = _run("hair sometime soon 1pm-5pm",
                  _Fallback([{"field": "date", "value": "2025-07-01", "source_quote": "sometime soon"}]))
    assert (result.status, result.status_reason) == ("clarification", "past_date")


def test_four_services_need_clarification():
    assert MAX_SERVICES == 3
    result = _run("nail, badminton, swimming and hair tomorrow 1pm-5pm")
    assert result.status == "clarification"
    assert result.status_reason == "too_many_services:4>3"


def test_three_services_pass_the_cap():
    result = _run("nail, badminton and hair tomorrow 1pm-5pm")
    assert not (result.status_reason or "").startswith("too_many_services")

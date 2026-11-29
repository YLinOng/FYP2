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


# --- A4 fallback merge: proposal shapes, locked facts, hard blocks ----------------------------

S5_001 = ("Good morning, I would like to book a badminton session and a swimming session for "
          "tomorrow, 16 July, at 3. Could you please help me arrange this?")
S1_003 = ("I need to book a badminton session, a haircut, and a facial for tomorrow, 16 July 2025, "
          "between 17:00 and 21:00, and please make sure the badminton session happens before the haircut.")
S6_001 = ("Good day! I would like to book a few services for tomorrow, Wednesday, July 16th. Could you "
          "please help me arrange a nail appointment, a badminton court session, a swimming session, and "
          "a hair styling appointment? I am hoping to get all of these scheduled within the afternoon "
          "window, between 12:00 and 17:00. Thank you very much for your assistance.")


class _RecordingFallback(_Fallback):
    def __init__(self, proposals):
        super().__init__(proposals)
        self.calls = 0

    def propose(self, **kw):
        self.calls += 1
        return super().propose(**kw)


def test_bare_time_string_does_not_settle_a_tentative_time():
    result = _run(S5_001, _Fallback([{"field": "time", "value": "15:00", "source_quote": "at 3"}]))
    assert (result.status, result.status_reason) == ("needs_review", "tentative:time")


def test_full_time_window_settles_a_tentative_time():
    window = {"start": "15:00", "end": "17:00"}
    result = _run(S5_001, _Fallback([{"field": "time", "value": window, "source_quote": "at 3"}]))
    assert "tentative" not in (result.status_reason or "")
    assert result.extracted_intent["time"] == window


def test_proposal_for_a_locked_field_is_ignored():
    fb = _RecordingFallback([{"field": "order", "value": ["Badminton", "Hair", "Facial"],
                              "source_quote": "badminton session happens before the haircut"}])
    a2 = _run(S1_003)
    a4 = _run(S1_003, fb)
    assert fb.calls == 1
    assert a4.status != "clarification"
    assert a4.extracted_intent["order"] == a2.extracted_intent["order"]


def test_hard_blocked_request_never_calls_the_fallback():
    fb = _RecordingFallback([])
    result = _run(S6_001, fb)
    assert fb.calls == 0
    assert result.status_reason == _run(S6_001).status_reason == "too_many_services:4>3"


S5_003 = ("Hey, I'm looking to book a swimming session and a badminton court for tomorrow, the 16th of "
          "July, but I'm really confused because I need to make sure I go swimming before I play "
          "badminton, although I actually need the badminton session to happen before I go swimming, "
          "so can you help me sort that out?")


def test_one_sided_time_window_is_a_valid_proposal():
    window = {"start": "13:00"}
    result = _run(S5_001, _Fallback([{"field": "time", "value": window, "source_quote": "at 3"}]))
    assert result.extracted_intent["time"] == window
    assert "tentative" not in (result.status_reason or "")


def test_contradictory_order_never_calls_the_fallback():
    fb = _RecordingFallback([{"field": "order", "value": ["Badminton", "Swimming"], "source_quote": "badminton"}])
    result = _run(S5_003, fb)
    assert fb.calls == 0
    assert result.status == "needs_review"
    assert result.status_reason == "tentative:order;unsupported:contradictory_order"


def test_hard_date_problems_are_marked_unsupported():
    from engine.parser import parse_request
    cases = {
        "hair on 30 February 2026 1pm-5pm": "invalid_calendar_date",
        "hair last Friday 1pm-5pm": "past_date_phrase",
        "hair on Friday, 17 July 2025 1pm-5pm": "contradictory_date",  # 17 July 2025 is a Thursday
    }
    for text, reason in cases.items():
        parsed = parse_request(text, CLOCK, {})
        assert reason in parsed.unsupported_conditions, text
        assert "date" in parsed.tentative_fields, text
        assert not parsed.needs_fallback, text


def test_no_fallback_when_every_field_is_locked():
    from engine.parser import parse_request
    parsed = parse_request("nail then hair tomorrow 1pm-5pm under RM200 within 10 km thanks so much lah",
                           CLOCK, {})
    assert set(parsed.locked_fields) >= {"services", "date", "time", "order", "budget", "distance"}
    assert not parsed.needs_fallback

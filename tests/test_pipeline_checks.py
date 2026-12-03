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


def test_vague_time_never_calls_the_fallback():
    fb = _RecordingFallback([{"field": "time", "value": {"start": "15:00"}, "source_quote": "at 3"}])
    result = _run(S5_001, fb)
    assert fb.calls == 0
    assert (result.status, result.status_reason) == ("needs_review", "tentative:time;unsupported:vague_time")
    assert result.extracted_intent["time"] is None


def test_approximate_time_never_calls_the_fallback():
    fb = _RecordingFallback([{"field": "time", "value": {"start": "15:00"}, "source_quote": "around 3pm"}])
    result = _run("hair and facial tomorrow around 3pm", fb)
    assert fb.calls == 0
    assert result.status == "needs_review"
    assert result.status_reason == "tentative:time;unsupported:approximate_time"


def test_time_proposal_shapes():
    from engine.pipeline import _is_valid_field_value
    assert _is_valid_field_value("time", {"start": "15:00", "end": "17:00"})
    assert _is_valid_field_value("time", {"start": "13:00"})
    assert not _is_valid_field_value("time", "15:00")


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


S2_004 = ("Hi, I'm looking to book a swimming session and a mani-pedi this Thursday between 1pm and 7pm. "
          "Any vendor is fine, hope you can help me sort this out!")


def test_order_from_a_plain_list_is_ignored():
    fb = _RecordingFallback([{"field": "order", "value": ["Swimming", "Nail"],
                              "source_quote": "a swimming session and a mani-pedi"}])
    result = _run(S2_004, fb)
    assert fb.calls == 1
    assert result.extracted_intent["order"] is None


def test_order_with_a_sequencing_cue_is_accepted():
    result = _run(S2_004, _Fallback([{"field": "order", "value": ["Swimming", "Nail"],
                                      "source_quote": "swimming then the mani-pedi"}]))
    assert result.extracted_intent["order"] == ["Swimming", "Nail"]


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


# --- A4 fallback may add services the grammar missed (locked services are a floor) ------------

MISSED = "badminton and swimmming tomorrow 3pm-6pm"  # "swimmming" is outside the vocabulary


def _services(text, proposal):
    return _run(text, _Fallback([{"field": "services", **proposal}])).extracted_intent["services"]


def test_fallback_adds_a_missed_service():
    assert _run(MISSED).extracted_intent["services"] == ["Badminton"]
    assert _services(MISSED, {"value": ["Badminton", "Swimming"], "source_quote": "swimmming"}) == ["Badminton", "Swimming"]


def test_added_services_always_keep_the_locked_ones():
    assert _services(MISSED, {"value": ["Swimming"], "source_quote": "swimmming"}) == ["Badminton", "Swimming"]


def test_added_service_needs_a_quote_from_unresolved_text():
    assert _services(MISSED, {"value": ["Badminton", "Swimming"], "source_quote": "badminton"}) == ["Badminton"]


def test_added_service_must_be_canonical():
    assert _services(MISSED, {"value": ["Badminton", "Aqua aerobics"], "source_quote": "swimmming"}) == ["Badminton"]


def test_proposal_that_adds_nothing_keeps_the_locked_list():
    assert _services(MISSED, {"value": ["Badminton"], "source_quote": "swimmming"}) == ["Badminton"]


def test_added_services_still_face_the_cap():
    result = _run("nail, hair and badminton and swimmming tomorrow 1pm-5pm",
                  _Fallback([{"field": "services", "value": ["Nail", "Hair", "Badminton", "Swimming"],
                              "source_quote": "swimmming"}]))
    assert (result.status, result.status_reason) == ("clarification", "too_many_services:4>3")

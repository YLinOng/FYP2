"""Order cues in the grammar parser, including contradictory order."""

import pytest

from engine.parser import parse_request

CLOCK = "2025-07-15T09:00:00+08:00"


def _parse(text):
    return parse_request(text, CLOCK, {})


def test_contradictory_order_goes_to_review():
    result = _parse("swimming and badminton tomorrow 1pm-5pm. I need to make sure I go swimming before I play "
                    "badminton, although I need the badminton session to happen before I go swimming")
    assert result.intent["order"] is None
    assert "order" in result.tentative_fields
    assert "order" not in result.locked_fields


def test_connector_and_later_reversal_contradict():
    result = _parse("hair then gym tomorrow 1pm-5pm, gym before hair")
    assert result.intent["order"] is None and "order" in result.tentative_fields


@pytest.mark.parametrize("text, order", [
    ("hair before gym tomorrow 1pm-5pm", ["Hair", "Gym"]),
    ("gym then hair tomorrow 1pm-5pm", ["Gym", "Hair"]),
    ("hair -> gym tomorrow 1pm-5pm", ["Hair", "Gym"]),
    ("facial after a haircut tomorrow 1pm-5pm", ["Hair", "Facial"]),
    ("nails after that a facial tomorrow 1pm-5pm", ["Nail", "Facial"]),
])
def test_consistent_order_is_locked(text, order):
    result = _parse(text)
    assert result.intent["order"] == order
    assert "order" not in result.tentative_fields


@pytest.mark.parametrize("text, order", [
    # Only the stated pair is ordered; the other service stays free
    ("I need a nail session, a swim and a gym workout tomorrow 8:30am-12pm. "
     "Make sure the nail appointment happens before the swimming session", ["Nail", "Swimming"]),
    ("book a manicure followed by a game of badminton tomorrow 1pm-5pm? "
     "I would also like a facial in the same window", ["Nail", "Badminton"]),
    ("a haircut and then badminton, and after that the gym tomorrow 1pm-7pm", ["Hair", "Badminton", "Gym"]),
])
def test_partial_order_keeps_only_stated_pairs(text, order):
    result = _parse(text)
    assert result.intent["order"] == order
    assert "order" not in result.tentative_fields


@pytest.mark.parametrize("text", [
    "hair before nails, and gym before facial tomorrow 1pm-5pm",   # two separate pairs
    "swim then gym tomorrow 1pm-5pm, also hair then gym",          # two services before one
])
def test_order_one_sequence_cannot_express_goes_to_review(text):
    result = _parse(text)
    assert result.intent["order"] is None and "order" in result.tentative_fields


@pytest.mark.parametrize("text, order", [
    # dev_S2_009: the back-reference orders the services named before it; the facial stays free
    ("Could you please help me book a badminton session and a nail appointment in that order, plus a "
     "facial treatment? I am looking for something tomorrow between 12:00 and 17:00", ["Badminton", "Nail"]),
    ("hair and gym in the order listed, and also a swim, tomorrow 1pm-5pm", ["Hair", "Gym"]),
    # after every service: all of them are ordered, as before
    ("a facial, a manicure and a haircut, in that order, tomorrow 1pm-6pm", ["Facial", "Nail", "Hair"]),
])
def test_back_reference_orders_services_named_before_it(text, order):
    result = _parse(text)
    assert result.intent["order"] == order
    assert "order" not in result.tentative_fields


@pytest.mark.parametrize("text", [
    "a haircut, in that order, and a gym session tomorrow 1pm-5pm",            # only one service before it
    "hair and gym tomorrow 1pm-5pm, not necessarily in that order",            # negated
])
def test_back_reference_without_two_services_or_negated_sets_no_order(text):
    assert _parse(text).intent["order"] is None


def test_times_are_not_order_cues():
    result = _parse("hair before 5pm and gym after lunch tomorrow")
    assert result.intent["order"] is None
    assert "order" not in result.tentative_fields

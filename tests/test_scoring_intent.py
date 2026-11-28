"""Intent scoring compares prediction fields with reference (canonical_intent) fields."""

from evaluation.scoring import score_intent

REF = {
    "services": ["Nail", "Swimming", "Gym"],
    "date": "2025-07-16",
    "time_window": {"label": "morning", "start_min": 510, "end_min": 720, "end_day_offset": 0},
    "order_edges": [[0, 1]],
    "budget_rm": 120,
    "distance_km": 1.7,
    "any_vendor_preference": False,
}
PRED = {
    "services": ["Gym", "Nail", "Swimming"],
    "date": "2025-07-16",
    "time": {"start": "08:30", "end": "12:00"},
    "order": ["Nail", "Swimming"],
    "budget": 120.0,
    "distance": 1.7,
}


def test_matching_prediction_is_exact_in_every_field():
    exact, fields = score_intent(PRED, REF)
    assert exact
    assert all(counts == {"tp": 1 if name != "services" else 3, "fp": 0, "fn": 0} for name, counts in fields.items())


def test_wrong_window_order_and_budget_are_errors():
    pred = {**PRED, "time": {"start": "08:30", "end": "11:00"}, "order": ["Swimming", "Nail"], "budget": 100}
    exact, fields = score_intent(pred, REF)
    assert not exact
    assert fields["time"] == fields["order"] == fields["budget"] == {"tp": 0, "fp": 1, "fn": 1}
    assert fields["distance"] == {"tp": 1, "fp": 0, "fn": 0}


def test_missing_and_extra_fields():
    ref = {**REF, "order_edges": [], "budget_rm": None}
    pred = {**PRED, "order": ["Nail", "Swimming"], "budget": None, "distance": None}
    _, fields = score_intent(pred, ref)
    assert fields["order"] == {"tp": 0, "fp": 1, "fn": 0}     # predicted an order nobody stated
    assert fields["budget"] == {"tp": 0, "fp": 0, "fn": 0}    # both absent
    assert fields["distance"] == {"tp": 0, "fp": 0, "fn": 1}  # missed the stated limit


def test_overnight_window_matches_absolute_reference_end():
    ref = {"services": ["Gym"], "date": "2025-07-16",
           "time_window": {"label": "late_night", "start_min": 1260, "end_min": 1530, "end_day_offset": 1}}
    pred = {"services": ["Gym"], "date": "2025-07-16", "time": {"start": "21:00", "end": "01:30"}}
    assert score_intent(pred, ref)[1]["time"] == {"tp": 1, "fp": 0, "fn": 0}


def test_three_service_chain_equals_two_edges():
    ref = {"services": ["Hair", "Badminton", "Gym"], "order_edges": [[0, 1], [1, 2]]}
    pred = {"services": ["Hair", "Badminton", "Gym"], "order": ["Hair", "Badminton", "Gym"]}
    assert score_intent(pred, ref)[1]["order"] == {"tp": 1, "fp": 0, "fn": 0}


def test_start_only_prediction_does_not_match_full_window():
    pred = {**PRED, "time": {"start": "08:30"}}
    assert score_intent(pred, REF)[1]["time"] == {"tp": 0, "fp": 1, "fn": 1}


def test_no_prediction_misses_every_stated_field():
    exact, fields = score_intent(None, REF)
    assert not exact and fields["services"]["fn"] == 3 and fields["time"]["fn"] == 1

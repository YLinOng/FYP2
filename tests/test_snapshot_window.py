"""Window filtering in bind_candidates, including windows that end the next day."""

import pytest

from engine.snapshot import _fits_window, bind_candidates

DAY = "2025-07-16"


def _slot(start, end):
    return {"start": f"{start}:00+08:00", "end": f"{end}:00+08:00"}


@pytest.mark.parametrize("window, start, end, fits", [
    ({"start": "21:00", "end": "01:30"}, "2025-07-16T23:00", "2025-07-17T00:30", True),   # crosses midnight
    ({"start": "21:00", "end": "01:30"}, "2025-07-16T21:00", "2025-07-16T22:00", True),
    ({"start": "21:00", "end": "01:30"}, "2025-07-17T00:30", "2025-07-17T02:00", False),  # ends after 01:30
    ({"start": "21:00", "end": "01:30"}, "2025-07-16T20:30", "2025-07-16T21:30", False),  # starts too early
    ({"start": "13:00", "end": "19:00"}, "2025-07-16T18:30", "2025-07-16T19:30", False),
    ({"start": "20:00", "end": "24:00"}, "2025-07-16T23:00", "2025-07-17T00:00", True),   # closing midnight
])
def test_fits_window(window, start, end, fits):
    assert _fits_window(_slot(start, end), window, DAY) is fits


def test_bind_keeps_late_slots_for_overnight_window():
    slots = [
        {"slot_id": "g1", "service": "Gym", "date": DAY, **_slot("2025-07-16T22:00", "2025-07-16T23:00")},
        {"slot_id": "g2", "service": "Gym", "date": DAY, **_slot("2025-07-16T19:00", "2025-07-16T20:00")},
        {"slot_id": "b1", "service": "Badminton", "date": DAY, **_slot("2025-07-16T23:30", "2025-07-17T01:30")},
    ]
    intent = {"services": ["Gym", "Badminton"], "date": DAY, "time": {"start": "21:00", "end": "01:30"}}
    bound = bind_candidates(intent, slots, {})
    assert [s["slot_id"] for s in bound["Gym"]] == ["g1"]
    assert [s["slot_id"] for s in bound["Badminton"]] == ["b1"]

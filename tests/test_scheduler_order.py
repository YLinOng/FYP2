"""Visit sequence for travel-buffer: stated order kept, unlisted services placed by start time."""

from engine.scheduler import _order_slots_for_travel


def _slot(slot_id, service, start):
    return {"slot_id": slot_id, "service": service,
            "start": f"2025-07-16T{start}:00+08:00", "end": f"2025-07-16T{start[:2]}:59:00+08:00"}


GYM, NAIL, SWIM = _slot("g", "Gym", "08:30"), _slot("n", "Nail", "09:30"), _slot("s", "Swimming", "11:00")


def _ids(slots):
    return [s["slot_id"] for s in slots]


def test_unlisted_service_keeps_its_time_position():
    # Order "Nail before Swimming"; the gym at 08:30 stays first rather than being pushed last
    assert _ids(_order_slots_for_travel([SWIM, NAIL, GYM], ["Nail", "Swimming"])) == ["g", "n", "s"]


def test_stated_order_overrides_start_time():
    # "Swimming before Nail" even though the nail slot starts earlier
    assert _ids(_order_slots_for_travel([GYM, NAIL, SWIM], ["Swimming", "Nail"])) == ["g", "s", "n"]


def test_no_order_is_start_time():
    assert _ids(_order_slots_for_travel([SWIM, GYM, NAIL], None)) == ["g", "n", "s"]

"""Clash rules shared by plan search and booking, so a plan the search shows can be booked.

A customer may never hold two confirmed bookings that
  - overlap in time (half-open, as the scheduler's customer-overlap code), or
  - leave less time between them than the TomTom drive between the two shops (travel-buffer).

A shop cannot sell a staff member or resource twice: a slot is taken when a confirmed booking
by anyone holds its staff_id or resource_id at an overlapping time. World slots of the same
unit do overlap (different packages offered at the same start), so booking one slot can take
several others.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable, Mapping, Sequence

from server.world import World


@dataclass(frozen=True)
class Clash:
    kind: str              # "overlap" or "travel"
    booking: Mapping[str, Any]
    travel_minutes: float = 0.0
    gap_minutes: float = 0.0


def customer_clash(world: World, slot: Mapping[str, Any], booking: Mapping[str, Any]) -> Clash | None:
    """How ``slot`` clashes with one of the customer's confirmed bookings, if it does."""
    s_start, s_end = world.abs_minutes(slot)
    b_start, b_end = int(booking["start_abs"]), int(booking["end_abs"])
    if s_start < b_end and b_start < s_end:
        return Clash("overlap", booking)
    if s_end <= b_start:
        gap = b_start - s_end
        travel, _ = world.travel(slot["vendor_id"], booking["vendor_id"])
    else:
        gap = s_start - b_end
        travel, _ = world.travel(booking["vendor_id"], slot["vendor_id"])
    if gap < travel:
        return Clash("travel", booking, travel_minutes=travel, gap_minutes=gap)
    return None


def first_customer_clash(
    world: World, slot: Mapping[str, Any], bookings: Iterable[Mapping[str, Any]],
) -> Clash | None:
    for booking in bookings:
        clash = customer_clash(world, slot, booking)
        if clash:
            return clash
    return None


def unit_taken(world: World, slot: Mapping[str, Any], bookings: Iterable[Mapping[str, Any]]) -> bool:
    """True when a confirmed booking (any customer) holds this slot's staff or resource then."""
    s_start, s_end = world.abs_minutes(slot)
    for booking in bookings:
        same_unit = booking["staff_id"] == slot["staff_id"] or booking["resource_id"] == slot["resource_id"]
        if same_unit and s_start < int(booking["end_abs"]) and int(booking["start_abs"]) < s_end:
            return True
    return False


def clash_text(world: World, clash: Clash) -> str:
    booking = clash.booking
    shop = world.vendors[booking["vendor_id"]]["name"]
    when = f"{_clock(booking['start_iso'])}-{_clock(booking['end_iso'])} on {_day(booking['date'])}"
    if clash.kind == "overlap":
        return f"overlaps your {booking['service'].lower()} booking at {shop} ({when})"
    return (f"leaves {int(clash.gap_minutes)} min to travel to or from your {booking['service'].lower()} booking "
            f"at {shop} ({when}); the drive takes {int(clash.travel_minutes)} min")


def booking_line(world: World, booking: Mapping[str, Any]) -> str:
    """A confirmed booking's shop and time, e.g. 'Nail Shop · 3:30pm–4:15pm, Thu 17 Jul'."""
    shop = world.vendors[booking["vendor_id"]]["name"]
    return f"{shop} · {_clock(booking['start_iso'])}–{_clock(booking['end_iso'])}, {_day(booking['date'])}"


def clash_item(world: World, slot: Mapping[str, Any], clash: Clash) -> str:
    """One left-out slot and why, e.g. 'Hair · Salon X, 2:00pm–3:30pm: 14 min drive'."""
    shop = world.vendors[slot["vendor_id"]]["name"]
    why = "overlaps" if clash.kind == "overlap" else f"{int(clash.travel_minutes)} min drive"
    return f"{slot['category']} · {shop}, {_clock_min(slot['start_min'])}–{_clock_min(slot['end_min'])}: {why}"


def plan_self_clashes(
    world: World, slots: Sequence[Mapping[str, Any]], allow_short_travel: bool = False,
) -> list[str]:
    """Overlap or too-short travel between the services of one new plan.

    ``allow_short_travel`` skips the travel check (the customer confirmed a warning); overlap always counts.
    """
    ordered = sorted(slots, key=lambda s: world.abs_minutes(s))
    problems = []
    for prev, nxt in zip(ordered, ordered[1:]):
        p_start, p_end = world.abs_minutes(prev)
        n_start, _ = world.abs_minutes(nxt)
        travel, _ = world.travel(prev["vendor_id"], nxt["vendor_id"])
        if n_start < p_end:
            problems.append(f"{prev['category']} and {nxt['category']} overlap")
        elif not allow_short_travel and n_start - p_end < travel:
            problems.append(f"{n_start - p_end} min between {prev['category']} and {nxt['category']} "
                            f"is less than the {int(travel)} min drive")
    return problems


def _clock(iso: str) -> str:
    return _clock_min(int(iso[11:13]) * 60 + int(iso[14:16]))


def _clock_min(minutes: int) -> str:
    hour, minute = divmod(int(minutes), 60)
    return f"{hour % 12 or 12}:{minute:02d}{'am' if hour < 12 else 'pm'}"


def _day(day: str) -> str:
    d = date.fromisoformat(day)
    return f"{d.strftime('%a')} {d.day} {d.strftime('%b')}"

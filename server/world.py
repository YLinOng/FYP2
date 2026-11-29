"""The demo's read-only world: shops, packages, slots and the TomTom travel matrix.

The app runs on world_2025_07_15_real14d.json (slots 16-29 July 2025) at the benchmark's fixed
clock, 2025-07-15T09:00+08:00, so "today" is always Tuesday 15 July 2025 and "tomorrow" is the
first bookable day. Slot records are built with builder.build_case_pack.slot_record, the same
view of a slot the benchmark gives every condition.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from typing import Any, Mapping

from builder.build_case_pack import slot_record
from common.paths import SNAPSHOT_14D
from common.travel_matrix import load_travel_matrix

CATEGORIES: tuple[str, ...] = ("Hair", "Nail", "Facial", "Badminton", "Gym", "Swimming")


@dataclass(frozen=True)
class World:
    clock_iso: str
    clock_date: date
    dates: tuple[str, ...]
    vendors: Mapping[str, Mapping[str, Any]]
    packages: Mapping[str, Mapping[str, Any]]
    slots: Mapping[str, Mapping[str, Any]]           # raw world slots by slot_id
    records: Mapping[str, Mapping[str, Any]]         # slot_record view by slot_id
    shop_catalogue: Mapping[str, Any]
    travel_matrix: Mapping[str, Mapping[str, Mapping[str, float]]]

    def abs_minutes(self, slot: Mapping[str, Any]) -> tuple[int, int]:
        """Half-open [start, end) in minutes from midnight of the clock date."""
        offset = (date.fromisoformat(slot["date"]) - self.clock_date).days * 1440
        return offset + int(slot["start_min"]), offset + int(slot["end_min"])

    def travel(self, from_vendor: str, to_vendor: str) -> tuple[float, float]:
        """(travel_minutes, distance_km); same shop is 0. Mirrors engine.scheduler._lookup_travel."""
        if from_vendor == to_vendor:
            return 0.0, 0.0
        entry = self.travel_matrix[from_vendor][to_vendor]
        return float(entry["travel_minutes"]), float(entry["distance_km"])


@lru_cache(maxsize=1)
def load_world() -> World:
    raw = json.loads(SNAPSHOT_14D.read_text(encoding="utf-8"))
    matrix, _ = load_travel_matrix(snapshot_version=raw["snapshot_version"])
    vendors = {v["vendor_id"]: v for v in raw["vendors"]}
    packages = {p["package_id"]: p for p in raw["packages"]}
    slots = {s["slot_id"]: s for s in raw["slots"]}
    records = {sid: slot_record(s, vendors[s["vendor_id"]]) for sid, s in slots.items()}
    # Same catalogue shape the benchmark packs pass to every condition
    catalogue = {"vendors": {vid: {"name": v["name"], "category": v["category"], "area": v["area"],
                                   "distance_from_kl_km": v["dist_from_kl_km"]} for vid, v in vendors.items()}}
    return World(
        clock_iso=raw["clock_iso"],
        clock_date=date.fromisoformat(raw["clock_iso"][:10]),
        dates=tuple(sorted({s["date"] for s in raw["slots"]})),
        vendors=vendors,
        packages=packages,
        slots=slots,
        records=records,
        shop_catalogue=catalogue,
        travel_matrix=matrix,
    )

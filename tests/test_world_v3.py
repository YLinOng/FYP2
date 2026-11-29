"""World snapshot v3 (real shops) and the gold labeller's exact budget comparison."""

import json
from collections import Counter

from builder.build_world import EXPECTED_COUNTS, SNAPSHOT_VERSION, build_world
from builder.verify_cpsat import classify_plan, sen

WORLD = build_world()


def test_split_and_scope():
    assert WORLD["snapshot_version"] == SNAPSHOT_VERSION
    assert Counter(v["category"] for v in WORLD["vendors"]) == EXPECTED_COUNTS
    assert all(v["in_scope"] for v in WORLD["vendors"])
    assert len({v["name"] for v in WORLD["vendors"]}) == 40


def test_build_is_deterministic():
    assert json.dumps(build_world(), sort_keys=True) == json.dumps(WORLD, sort_keys=True)


def test_every_slot_fits_its_opening_hours():
    vendors = {v["vendor_id"]: v for v in WORLD["vendors"]}
    for s in WORLD["slots"]:
        v = vendors[s["vendor_id"]]
        assert v["open_min"] <= s["start_min"] and s["end_min"] <= v["close_min"], s["slot_id"]


def test_public_facts_are_kept_and_labelled():
    by_name = {v["name"]: v for v in WORLD["vendors"]}
    beaute = by_name["Beauté Library Mid Valley"]
    assert (beaute["open_min"], beaute["close_min"], beaute["hours_basis"]) == (660, 1200, "public")
    kombes = [p for p in WORLD["packages"] if p["vendor_id"] == by_name["KOMBES Kampung Pandan Badminton"]["vendor_id"]]
    assert {(p["duration_min"], p["price_rm"], p["price_basis"]) for p in kombes} >= {
        (60, 15.0, "published_hourly_rate"), (120, 30.0, "derived_from_published_hourly_rate")}
    assert all(p["price_basis"] == "generated" or p["price_basis"].startswith(("published", "derived"))
               for p in WORLD["packages"])


def test_budget_compares_in_sen():
    assert sen(21.6) + sen(43.2) == sen(64.8)
    plan = ({"start_min": 600, "end_min": 660, "price_rm": 21.6, "vendor_id": "v_1", "slot_id": "a",
             "dist_from_kl_km": 1.0},
            {"start_min": 660, "end_min": 780, "price_rm": 43.2, "vendor_id": "v_1", "slot_id": "b",
             "dist_from_kl_km": 1.0})
    assert "budget" not in classify_plan(plan, {"budget_rm": 64.8}, [], "c")
    assert "budget" in classify_plan(plan, {"budget_rm": 64.79}, [], "c")

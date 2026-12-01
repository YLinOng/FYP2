"""Real-user pack: built from the 14-day world by the option-a-pack-v3 rules, and loadable by the runner."""

import json
from collections import Counter

from builder.build_real_user_pack import CAP_K, build_pack
from common.paths import SNAPSHOT, SNAPSHOT_14D
from evaluation.runner import load_benchmark_pack

PACK = build_pack()
CASES = {c["case_id"]: c for c in PACK["cases"]}


def test_statuses_follow_the_annotation():
    assert len(CASES) == 55
    assert Counter(c["expected_status"] for c in CASES.values()) == {
        "completed": 30, "needs_review": 19, "clarification": 6}
    for c in CASES.values():
        assert c["is_ambiguous"] == (c["annotated_status"] != "solvable")
        assert c["form_representable"] == (c["annotated_status"] == "solvable")


def test_ambiguous_cases_get_no_slots_as_in_test_200():
    for c in CASES.values():
        if c["is_ambiguous"]:
            assert c["candidate_slots"] == [] and c["reference"]["plan_violations"] == {}


def test_pools_match_the_requested_services_and_cap():
    for c in CASES.values():
        if c["is_ambiguous"]:
            continue
        intent = c["reference"]["canonical_intent"]
        sizes = Counter(s["service"] for s in c["candidate_slots"])
        assert set(sizes) == set(intent["services"]), c["case_id"]
        assert max(sizes.values()) <= CAP_K
        assert all(s["date"] == intent["date"] for s in c["candidate_slots"])
        assert len(c["reference"]["plan_violations"]) <= 1728  # test_200's largest universe


def test_only_the_two_capped_cases_have_no_feasible_plan():
    no_plan = {cid for cid, c in CASES.items() if not c["is_ambiguous"] and not c["reference"]["ref_best_plan_id"]}
    assert no_plan == {"real_10_R04_L", "real_30_R15_S"}


def test_real_05_clock_and_no_slot_before_it():
    c = CASES["real_05_R02_S"]
    assert c["scenario_clock_iso"] == "2025-07-16T09:00:00+08:00"
    assert c["reference"]["canonical_intent"]["date"] == "2025-07-16"
    assert all(s["start"] >= c["scenario_clock_iso"] for s in c["candidate_slots"])
    assert all(c["scenario_clock_iso"] == "2025-07-15T09:00:00+08:00"
               for cid, c in CASES.items() if cid != "real_05_R02_S")


def test_start_only_time_is_not_given_an_end():
    c = CASES["real_42_R21_S"]  # "haircut done first at 11am"
    assert c["reference"]["canonical_intent"]["time"] == {"start": "11:00", "end": None}
    assert all(s["start"][11:16] >= "11:00" for s in c["candidate_slots"])


def test_weekday_hours_are_used_on_their_days():
    for c in CASES.values():
        hours = c["vendor_opening_hours"]
        if "v_07" in hours and c["reference"]["canonical_intent"]["date"] == "2025-07-20":  # Sunday
            assert hours["v_07"] == {"open": "10:30", "close": "18:30", "close_day_offset": 0}


def test_shared_days_match_the_three_day_world():
    short = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    long = json.loads(SNAPSHOT_14D.read_text(encoding="utf-8"))
    days = {s["date"] for s in short["slots"]}
    assert short["slots"] == [s for s in long["slots"] if s["date"] in days]
    assert short["packages"] == long["packages"] and short["kl_center"] == long["kl_center"]


def test_runner_loads_the_pack(tmp_path):
    path = tmp_path / "pack.json"
    path.write_text(json.dumps(PACK), encoding="utf-8")
    inputs, refs, forms = load_benchmark_pack(path)
    assert len(inputs) == len(refs) == 55
    assert sum(f is not None for f in forms.values()) == 30
    # Annotation notes and statuses stay out of what a system sees
    assert not any("annotation" in json.dumps(i.__dict__, default=str) for i in inputs)

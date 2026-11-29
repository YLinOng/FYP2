"""Build the evaluation case packs read by evaluation.runner.load_benchmark_pack.

Run from the repo root:
    python -m builder.build_case_pack            # dry run: build and validate in memory, write nothing
    python -m builder.build_case_pack --write    # write data/option_a/pack/<PACK_VERSION>/{dev_40,test_200}_pack.json

Each case joins its spec (dev_40/test_200), request text (*_prompted), slot details (world
snapshot) and labels into one item:
  inputs     case_id, request_text, scenario_clock_iso, candidate_slots, vendor_opening_hours,
             shop_catalogue (the TomTom matrix is attached by the runner at run time)
  reference  canonical_intent, plan_violations (every plan), feasible_utilities, plan_tie_breakers,
             ref_best_plan_id (opened only for scoring)
  flags      form_representable (A1-eligible), is_ambiguous (review/clarification expected)
Plan labels are recomputed with builder.verify_cpsat (4 codes, TomTom travel), cross-checked with
CP-SAT, and must agree with gold_reference.jsonl or nothing is written. Cases carry no gold_status:
they have not been human-reviewed, and the runner admits unmarked cases by default.
Existing pack files are never overwritten.
"""
import argparse
import hashlib
import itertools
import json
import sys
from datetime import datetime, timedelta

from builder.verify_cpsat import cpsat_feasible_set, evaluate_pools, plan_utility, travel_matrix_info
from common.paths import OPTION_A, SNAPSHOT, TRAVEL_MATRIX

# v1 (data/option_a/pack/*.json) predates the midnight-window fix; v2 is the fictional-vendor world;
# v3 is world snapshot v3 (real shops). Each version gets its own folder.
PACK_VERSION = "option-a-pack-v3"
PACK_DIR = OPTION_A / "pack" / PACK_VERSION
SPLITS = {"dev": "dev_40", "test": "test_200"}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def iso(day, minutes):
    return (datetime.fromisoformat(day) + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S+08:00")


def hhmm(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def slot_record(slot, vendor):
    """What a system may see about a slot: no staff, resources, coordinates or labels."""
    return {
        "slot_id": slot["slot_id"], "service": slot["category"], "vendor_id": slot["vendor_id"],
        "vendor_name": vendor["name"], "package_id": slot["package_id"], "date": slot["date"],
        "start": iso(slot["date"], slot["start_min"]), "end": iso(slot["date"], slot["end_min"]),
        "price": slot["price_rm"], "review_score": vendor["mean_review"],
        "distance_from_kl_km": vendor["dist_from_kl_km"],
    }


def plan_id(slot_ids):
    return "|".join(sorted(slot_ids))


def reference_for(case, gold, slots):
    intent = case["canonical_intent"]
    ref = {"canonical_intent": gold["canonical_intent"], "plan_violations": {}, "feasible_utilities": {},
           "plan_tie_breakers": {}, "ref_best_plan_id": None}
    if not case.get("candidate_slot_ids"):
        return ref
    pools = [[slots[s] for s in pool] for pool in case["candidate_slot_ids"]]
    ev = evaluate_pools(pools, intent, [], case["customer_id"])
    if cpsat_feasible_set(pools, intent, [], case["customer_id"]) != ev["feasible_set"]:
        raise SystemExit(f"{case['case_id']}: CP-SAT disagrees with enumeration")
    edges = [tuple(e) for e in intent.get("order_edges", [])]
    for combo in itertools.product(*pools):
        ids = [s["slot_id"] for s in combo]
        pid = plan_id(ids)
        ref["plan_violations"][pid] = ev["labels"][tuple(ids)]
        if not ev["labels"][tuple(ids)]:
            ref["feasible_utilities"][pid] = round(plan_utility(combo, edges), 9)
            first = min(combo, key=lambda s: s["start_min"])
            ref["plan_tie_breakers"][pid] = [sum(s["price_rm"] for s in combo),
                                             iso(first["date"], first["start_min"]), sorted(ids)]
    ref["ref_best_plan_id"] = plan_id(ev["best_plan"]) if ev["best_plan"] else None

    # Must agree with the stored gold summary
    stored = (gold["total_plans"], gold["feasible_count"],
              plan_id(gold["reference_best_plan"]) if gold["reference_best_plan"] else None)
    built = (len(ref["plan_violations"]), len(ref["feasible_utilities"]), ref["ref_best_plan_id"])
    if stored != built:
        raise SystemExit(f"{case['case_id']}: pack {built} disagrees with gold_reference {stored}")
    # The scorer's subset tie-break must pick the same best plan on the full universe
    if ref["feasible_utilities"]:
        by_rule = min(ref["feasible_utilities"], key=lambda p: (
            -ref["feasible_utilities"][p], *ref["plan_tie_breakers"][p][:2], tuple(ref["plan_tie_breakers"][p][2])))
        if by_rule != ref["ref_best_plan_id"]:
            raise SystemExit(f"{case['case_id']}: tie-break rule picks {by_rule}, gold best is {ref['ref_best_plan_id']}")
    return ref


def build_split(split, world, gold):
    name = SPLITS[split]
    slots = {s["slot_id"]: s for s in world["slots"]}
    vendors = {v["vendor_id"]: v for v in world["vendors"]}
    catalogue = {"vendors": {vid: {"name": v["name"], "category": v["category"], "area": v["area"],
                                   "distance_from_kl_km": v["dist_from_kl_km"]} for vid, v in vendors.items()}}
    texts = {r["case_id"]: r["raw_request_text"] for r in read(OPTION_A / f"{name}_prompted.jsonl")}
    items = []
    for case in read(OPTION_A / f"{name}.jsonl"):
        cid = case["case_id"]
        slot_ids = [s for pool in case.get("candidate_slot_ids") or [] for s in pool]
        involved = sorted({slots[s]["vendor_id"] for s in slot_ids})
        items.append({
            "case_id": cid,
            "split": split,
            "stratum": case["stratum"],
            "target_trap": case.get("target_trap"),
            "expected_status": case["expected_status"],
            "request_text": texts[cid],
            "scenario_clock_iso": case["clock_iso"],
            "candidate_slots": [slot_record(slots[s], vendors[slots[s]["vendor_id"]]) for s in slot_ids],
            "vendor_opening_hours": {vid: {"open": hhmm(vendors[vid]["open_min"]),
                                           # 24-hour clock plus close_day_offset (02:00 + 1, not 26:00)
                                           "close": hhmm(vendors[vid]["close_min"]
                                                         - 1440 * vendors[vid]["close_day_offset"]),
                                           "close_day_offset": vendors[vid]["close_day_offset"]} for vid in involved},
            "shop_catalogue": catalogue,
            "form_representable": bool(case.get("a1_eligible")),
            "is_ambiguous": case["expected_status"] in ("needs_review", "clarification"),
            "reference": reference_for(case, gold[cid], slots),
        })
    return items


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)

    world = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    gold = {g["case_id"]: g for g in read(OPTION_A / "gold_reference.jsonl")}
    sources = {p.name: sha(p) for p in [SNAPSHOT, TRAVEL_MATRIX, OPTION_A / "manifest.json",
                                         *(OPTION_A / f"{n}{s}.jsonl" for n in SPLITS.values() for s in ("", "_prompted")),
                                         OPTION_A / "gold_reference.jsonl"]}
    packs = {}
    for split, name in SPLITS.items():
        items = build_split(split, world, gold)
        packs[split] = {
            "pack": {"version": PACK_VERSION, "split": split, "cases": len(items),
                     "violation_codes": ["customer-overlap", "travel-buffer", "budget", "distance"],
                     "travel_model": travel_matrix_info(), "built_from_sha256": sources},
            "cases": items,
        }
        plans = sum(len(i["reference"]["plan_violations"]) for i in items)
        print(f"{split}: {len(items)} cases, {plans} plans, "
              f"{sum(1 for i in items if i['reference']['ref_best_plan_id'])} with a best plan, "
              f"{sum(i['is_ambiguous'] for i in items)} ambiguous, {sum(i['form_representable'] for i in items)} A1-eligible")
    if not args.write:
        print("Dry run: built and validated in memory, nothing written. Re-run with --write.")
        return 0

    PACK_DIR.mkdir(parents=True, exist_ok=False)  # a new version folder each time
    sums = []
    for split, name in SPLITS.items():
        path = PACK_DIR / f"{name}_pack.json"
        with path.open("x", encoding="utf-8") as fh:  # exclusive create: never overwrite a pack
            json.dump(packs[split], fh, ensure_ascii=False, indent=1)
        sums.append(f"{sha(path)}  {path.name}\n")
        print(f"Wrote {path.relative_to(OPTION_A.parent.parent)} ({path.stat().st_size // 1024} KB)")
    with (PACK_DIR / "SHA256SUMS").open("x", encoding="utf-8") as fh:
        fh.write("".join(sums))
    return 0


if __name__ == "__main__":
    sys.exit(main())

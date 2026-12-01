"""Build the real-user evaluation pack read by evaluation.runner.load_benchmark_pack.

Run from the repo root:
    python -m builder.build_real_user_pack            # dry run: build and validate in memory, write nothing
    python -m builder.build_real_user_pack --write    # write data/real_user/pack/<PACK_VERSION>/real_user_55_pack.json

Inputs: data/real_user/real_user_55_benchmark.jsonl (human-written requests with annotated intent
and status), world_2025_07_15_real14d.json (slots 16-29 July; its 16-18 July slots are identical to
world_2025_07_15.json) and the TomTom matrix.

Cases follow the option-a-pack-v3 construction rules so results can be set beside test_200:
  solvable                 -> expected_status "completed". Candidate pools come from
                              cases_construct.bind_pools (same date/window filter and even spacing),
                              capped at CAP_K slots per service (the largest synthetic tier, and the
                              product's candidate limit). Plan labels come from builder.verify_cpsat
                              and are cross-checked with CP-SAT. A1-eligible. The cap is applied
                              without looking at the labels, so a case may keep no feasible plan
                              (real_10 and real_30 at CAP_K 12, decided 30 Nov 2026): its correct
                              answer is then "no plan fits", like test_200's infeasible (S4) cases.
  review_or_clarification  -> "needs_review"; unsupported_input -> "clarification". As S5/S6 in
                              test_200: is_ambiguous, no candidate slots, empty reference, not A1-eligible.
Time: the annotated start/end only. A missing start means from opening (or from the clock time on
the clock's own day), a missing end means to closing. canonical_intent keeps time as {start, end}
in HH:MM rather than time_window, so a start-only request is not given an invented end; scoring,
A1 and the engine all read this form.
Opening hours are those of the case's date (published weekday hours where the world has them).
The annotated status and notes are kept for analysis; the runner never passes them to a system.
Existing pack files are never overwritten.
"""
import argparse
import itertools
import json
import re
import sys
from datetime import date

from builder.build_case_pack import hhmm, iso, plan_id, read, sha, slot_record
from builder.cases_construct import bind_pools
from builder.verify_cpsat import cpsat_feasible_set, evaluate_pools, plan_utility, travel_matrix_info
from common.paths import REAL_USER, SNAPSHOT_14D, TRAVEL_MATRIX

PACK_VERSION = "real-user-pack-v1"
PACK_DIR = REAL_USER / "pack" / PACK_VERSION
SOURCE = REAL_USER / "real_user_55_benchmark.jsonl"
PACK_NAME = "real_user_55_pack.json"
SPLIT = "real_user"

CAP_K = 12
CLOCK_TIME = "T09:00:00+08:00"  # the time of day used by every option-a-pack-v3 case
CATEGORIES = {c.lower(): c for c in ("Hair", "Nail", "Facial", "Badminton", "Gym", "Swimming")}
STATUS_MAP = {"solvable": "completed", "review_or_clarification": "needs_review", "unsupported_input": "clarification"}
MAX_SERVICES = 3
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
REQUIRED = ("case_id", "split", "source_id", "prompt_length", "phenomenon", "scenario_clock_iso", "world_id",
            "user_message", "expected_status", "reference_intent", "annotation_notes")


def minutes(hm):
    h, m = hm.split(":")
    return int(h) * 60 + int(m)


def clock_iso(row):
    """Bare dates get the packs' 09:00 Malaysia time; a full timestamp is kept as given."""
    value = row["scenario_clock_iso"]
    return value if "T" in value else value + CLOCK_TIME


def check_row(row, world_dates):
    """Reject a malformed annotation before anything is built from it."""
    cid = row.get("case_id", "?")
    missing = [k for k in REQUIRED if k not in row]
    if missing:
        raise SystemExit(f"{cid}: missing fields {missing}")
    if row["expected_status"] not in STATUS_MAP:
        raise SystemExit(f"{cid}: unknown expected_status {row['expected_status']!r}")
    if row["world_id"] != SNAPSHOT_14D.stem:
        raise SystemExit(f"{cid}: world_id {row['world_id']!r} is not {SNAPSHOT_14D.stem}")
    if not row["user_message"].strip():
        raise SystemExit(f"{cid}: empty user_message")
    ri = row["reference_intent"]
    services = ri.get("services") or []
    if any(s not in CATEGORIES for s in services) or len(set(services)) != len(services):
        raise SystemExit(f"{cid}: services {services} must be distinct names from {sorted(CATEGORIES)}")
    if ri.get("order") and (set(ri["order"]) - set(services) or len(set(ri["order"])) != len(ri["order"])):
        raise SystemExit(f"{cid}: order {ri['order']} must be distinct services from {services}")
    if ri.get("date"):
        date.fromisoformat(ri["date"])
    t = ri.get("time") or {}
    for key in ("start", "end"):
        if t.get(key) is not None and not HHMM.match(t[key]):
            raise SystemExit(f"{cid}: time.{key} {t[key]!r} is not HH:MM")
    if t.get("start") and t.get("end") and minutes(t["end"]) <= minutes(t["start"]):
        raise SystemExit(f"{cid}: time window ends at or before its start")
    if row["expected_status"] == "solvable":
        if not (1 <= len(services) <= MAX_SERVICES):
            raise SystemExit(f"{cid}: a solvable case needs 1 to {MAX_SERVICES} services")
        if ri.get("date") not in world_dates:
            raise SystemExit(f"{cid}: solvable date {ri.get('date')} has no slots in {SNAPSHOT_14D.name}")
        if ri["date"] < clock_iso(row)[:10]:
            raise SystemExit(f"{cid}: solvable date {ri['date']} is before the clock {clock_iso(row)}")


def canonical_intent(ri):
    services = ri.get("services") or []
    t = ri.get("time") or {}
    time = {"start": t.get("start"), "end": t.get("end")} if (t.get("start") or t.get("end")) else None
    order = ri.get("order") or []
    idx = [services.index(s) for s in order]
    return {
        "services": [CATEGORIES[s] for s in services] or None,
        "date": ri.get("date"),
        "time": time,
        "order_edges": [[a, b] for a, b in zip(idx, idx[1:])],
        "budget_rm": ri.get("budget"),
        "distance_km": ri.get("distance"),
        "any_vendor_preference": False,
    }


def pools_for(intent, clock):
    """Candidate pools: the case's date, inside its window, not before the clock, at most CAP_K each."""
    day = intent["date"]
    t = intent["time"] or {}
    start = minutes(t["start"]) if t.get("start") else 0
    if day == clock[:10]:
        start = max(start, minutes(clock[11:16]))
    end = minutes(t["end"]) if t.get("end") else 10 ** 4  # no end: to closing, including after midnight
    return start, end


def hours_on(vendor, day):
    """Opening hours on ``day``: published weekday hours when the world has them, else the usual hours."""
    special = (vendor.get("weekday_hours") or {}).get(date.fromisoformat(day).strftime("%a"))
    if special:
        o, c, off = special["open_min"], special["close_min"], 0
    else:
        o, c, off = vendor["open_min"], vendor["close_min"], vendor["close_day_offset"]
    return {"open": hhmm(o), "close": hhmm(c - 1440 * off), "close_day_offset": off}


def reference_for(cid, pools, intent):
    """Plan labels over every combination, as builder.build_case_pack.reference_for builds them."""
    ref = {"canonical_intent": intent, "plan_violations": {}, "feasible_utilities": {},
           "plan_tie_breakers": {}, "ref_best_plan_id": None}
    customer = f"cust_{cid}"
    ev = evaluate_pools(pools, intent, [], customer)
    if cpsat_feasible_set(pools, intent, [], customer) != ev["feasible_set"]:
        raise SystemExit(f"{cid}: CP-SAT disagrees with enumeration")
    edges = [tuple(e) for e in intent["order_edges"]]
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
    if ref["feasible_utilities"]:
        # The scorer's subset tie-break must pick the same best plan on the full universe
        by_rule = min(ref["feasible_utilities"], key=lambda p: (
            -ref["feasible_utilities"][p], *ref["plan_tie_breakers"][p][:2], tuple(ref["plan_tie_breakers"][p][2])))
        if by_rule != ref["ref_best_plan_id"]:
            raise SystemExit(f"{cid}: tie-break rule picks {by_rule}, enumeration best is {ref['ref_best_plan_id']}")
    return ref


def build_case(row, world, vendors, catalogue):
    cid = row["case_id"]
    clock = clock_iso(row)
    intent = canonical_intent(row["reference_intent"])
    status = row["expected_status"]
    item = {
        "case_id": cid,
        "split": SPLIT,
        "stratum": None,
        "target_trap": None,
        "expected_status": STATUS_MAP[status],
        "request_text": row["user_message"],
        "scenario_clock_iso": clock,
        "candidate_slots": [],
        "vendor_opening_hours": {},
        "shop_catalogue": catalogue,
        "form_representable": status == "solvable",
        "is_ambiguous": status != "solvable",
        "reference": {"canonical_intent": intent, "plan_violations": {}, "feasible_utilities": {},
                      "plan_tie_breakers": {}, "ref_best_plan_id": None},
        "source_id": row["source_id"],
        "prompt_length": row["prompt_length"],
        "phenomenon": row["phenomenon"],
        "annotated_status": status,
        "annotation_notes": row["annotation_notes"],
    }
    if status != "solvable":
        return item

    start, end = pools_for(intent, clock)
    pools = bind_pools(world["slots"], intent["services"], intent["date"], start, end, CAP_K)
    empty = [svc for svc, pool in zip(intent["services"], pools) if not pool]
    if empty:
        raise SystemExit(f"{cid}: no candidate slots for {empty} on {intent['date']} in the requested window")
    ref = reference_for(cid, pools, intent)
    involved = sorted({s["vendor_id"] for pool in pools for s in pool})
    item["candidate_slots"] = [slot_record(s, vendors[s["vendor_id"]]) for pool in pools for s in pool]
    item["vendor_opening_hours"] = {vid: hours_on(vendors[vid], intent["date"]) for vid in involved}
    item["reference"] = ref
    return item


def build_pack():
    world = json.loads(SNAPSHOT_14D.read_text(encoding="utf-8"))
    rows = read(SOURCE)
    ids = [r.get("case_id") for r in rows]
    if len(set(ids)) != len(ids):
        raise SystemExit("duplicate case_id in " + SOURCE.name)
    world_dates = {s["date"] for s in world["slots"]}
    for row in rows:
        check_row(row, world_dates)

    vendors = {v["vendor_id"]: v for v in world["vendors"]}
    catalogue = {"vendors": {vid: {"name": v["name"], "category": v["category"], "area": v["area"],
                                   "distance_from_kl_km": v["dist_from_kl_km"]} for vid, v in vendors.items()}}
    items = [build_case(row, world, vendors, catalogue) for row in rows]
    return {
        "pack": {
            "version": PACK_VERSION, "split": SPLIT, "cases": len(items),
            "violation_codes": ["customer-overlap", "travel-buffer", "budget", "distance"],
            "travel_model": travel_matrix_info(),
            "construction": {"cap_k_per_service": CAP_K, "clock_time_for_bare_dates": CLOCK_TIME,
                             "status_map": STATUS_MAP, "pool_rule": "cases_construct.bind_pools",
                             "cap_applied": "same for every case, without looking at labels",
                             "ambiguous_cases": "no candidate slots, empty reference, not A1-eligible"},
            "built_from_sha256": {p.name: sha(p) for p in (SNAPSHOT_14D, TRAVEL_MATRIX, SOURCE)},
        },
        "cases": items,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)

    pack = build_pack()
    items = pack["cases"]
    for i in items:
        if i["expected_status"] == "completed":
            ref = i["reference"]
            sizes = [sum(1 for s in i["candidate_slots"] if s["service"] == svc)
                     for svc in ref["canonical_intent"]["services"]]
            print(f"  {i['case_id']:16} pools={sizes} plans={len(ref['plan_violations'])} "
                  f"feasible={len(ref['feasible_utilities'])}")
    plans = sum(len(i["reference"]["plan_violations"]) for i in items)
    print(f"{SPLIT}: {len(items)} cases, {plans} plans, "
          f"{sum(1 for i in items if i['reference']['ref_best_plan_id'])} with a best plan, "
          f"{sum(i['is_ambiguous'] for i in items)} ambiguous, {sum(i['form_representable'] for i in items)} A1-eligible")
    if not args.write:
        print("Dry run: built and validated in memory, nothing written. Re-run with --write.")
        return 0

    PACK_DIR.mkdir(parents=True, exist_ok=False)  # a new version folder each time
    path = PACK_DIR / PACK_NAME
    with path.open("x", encoding="utf-8") as fh:  # exclusive create: never overwrite a pack
        json.dump(pack, fh, ensure_ascii=False, indent=1)
    with (PACK_DIR / "SHA256SUMS").open("x", encoding="utf-8") as fh:
        fh.write(f"{sha(path)}  {path.name}\n")
    print(f"Wrote {path.relative_to(REAL_USER.parent.parent)} ({path.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

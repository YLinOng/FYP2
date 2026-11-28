import hashlib
import json
import random
from collections import Counter
from pathlib import Path

from builder.verify_cpsat import classify_plan, cpsat_feasible_set, evaluate_pools
from common.paths import OPTION_A, SNAPSHOT

STRATUM_COUNTS = {
    "dev":  {"S1": 7,  "S2": 9,  "S3": 10, "S4": 6,  "S5": 5,  "S6": 3},
    "test": {"S1": 35, "S2": 45, "S3": 50, "S4": 30, "S5": 25, "S6": 15},
}

IN_SCOPE_CATS = ["Hair", "Nail", "Facial", "Badminton", "Gym", "Swimming"]
WINDOWS = [
    ("morning",   510, 720),   # 08:30-12:00
    ("afternoon", 720, 1020),  # 12:00-17:00
    ("evening",  1020, 1260),  # 17:00-21:00
    ("tight_pm",  810, 1020),  # 13:30-17:00
    ("full_pm",   780, 1140),  # 13:00-19:00
]
# The 4 active codes. staff-overlap and resource-overlap were dropped on 29 Nov 2026: staff,
# resources and existing bookings are never known at evaluation time.
VIOLATION_TARGETS = ["customer-overlap", "travel-buffer", "budget", "distance"]
STYLES = ["terse_mobile", "polite_full", "malaysian_casual", "multi_clause_messy"]


def bind_pools(all_slots: list[dict], categories: list[str], date: str, start_m: int, end_m: int, cap_k: int) -> list[list[dict]]:
    pools = []
    for cat in categories:
        matched = [
            s for s in all_slots
            if s["category"] == cat and s["date"] == date
            and s["start_min"] >= start_m and s["end_min"] <= end_m
        ]
        matched.sort(key=lambda s: (s["start_min"], s["vendor_id"], s["package_id"], s["slot_id"]))
        if len(matched) > cap_k:
            # evenly spaced picks across the window so later slots can follow earlier ones
            step = (len(matched) - 1) / (cap_k - 1)
            matched = [matched[round(i * step)] for i in range(cap_k)]
        pools.append(matched)
    return pools


def make_decoys(pools: list[list[dict]], customer_id: str, case_id: str) -> list[dict]:
    """Colliding non-confirmed bookings that every system must ignore."""
    decoys = []
    statuses = ["pending", "cancelled", "completed", "no_show"]
    flat = [s for p in pools for s in p]
    for idx, st in enumerate(statuses):
        if not flat:
            break
        s = flat[idx % len(flat)]
        decoys.append({
            "booking_id": f"{case_id}_decoy_{st}",
            "status": st,
            "customer_id": customer_id,
            "staff_id": s["staff_id"],
            "resource_id": s["resource_id"],
            "start_min": s["start_min"],
            "end_min": s["end_min"],
        })
    return decoys


def greedy_a1_pick(pools: list[list[dict]], bookings: list[dict], customer_id: str):
    """A1's plan: the earliest slot of each service (bookings are not known, so not read)."""
    if any(not p for p in pools):
        return None
    return tuple(p[0] for p in pools)


def build_solvable_or_trap_case(world: dict, rng: random.Random, split: str, stratum: str, idx: int, trap: str | None):
    case_id = f"{split}_{stratum}_{idx:03d}"
    customer_id = f"cust_{case_id}"
    dates = ["2025-07-16", "2025-07-17", "2025-07-18"]

    for _attempt in range(120):
        num_svcs = 3 if (idx % 3 == 0 and stratum in ("S1", "S2", "S3")) else 2
        cats = rng.sample(IN_SCOPE_CATS, num_svcs)
        date = dates[idx % len(dates)]
        win_label, w_start, w_end = rng.choice(WINDOWS)
        # Alternate small tier (4 slots) and scaled tier (8-12 slots)
        cap_k = 4 if (idx % 2 == 0) else rng.choice([8, 10, 12])
        if trap in ("budget", "distance"):
            # 4-slot pools rarely contain a cheaper/closer alternative than the greedy pick
            cap_k = rng.choice([8, 10, 12])
        pools = bind_pools(world["slots"], cats, date, w_start, w_end, cap_k)
        if any(len(p) < 3 for p in pools):
            continue

        bookings = make_decoys(pools, customer_id, case_id)
        order_edges = [[0, 1]] if (trap == "travel-buffer" or (stratum in ("S1", "S2") and idx % 2 == 1)) else []
        intent = {
            "services": cats,
            "date": date,
            "time_window": {"label": win_label, "start_min": w_start, "end_min": w_end, "end_day_offset": 0},
            "order_edges": order_edges,
            "budget_rm": None,
            "distance_km": None,
            "any_vendor_preference": (idx % 4 == 0),
        }

        base_eval = evaluate_pools(pools, intent, bookings, customer_id)
        if not base_eval["feasible_set"]:
            continue

        # S3 customer-overlap: a feasible plan exists, but A1's earliest-slot plan double-books the customer
        if stratum == "S3" and trap == "customer-overlap":
            a1 = greedy_a1_pick(pools, bookings, customer_id)
            if not a1 or "customer-overlap" not in classify_plan(a1, intent, bookings, customer_id):
                continue

        if stratum == "S3" and trap == "budget":
            a1 = greedy_a1_pick(pools, bookings, customer_id)
            if not a1:
                continue
            a1_price = sum(s["price_rm"] for s in a1)
            feas_prices = []
            for p_ids in base_eval["feasible_set"]:
                slots_map = {s["slot_id"]: s for pool in pools for s in pool}
                feas_prices.append(sum(slots_map[sid]["price_rm"] for sid in p_ids))
            min_p = min(feas_prices)
            if min_p >= a1_price:
                continue
            intent["budget_rm"] = min_p + max(0, (a1_price - min_p) // 2 - 1)

        if stratum == "S3" and trap == "distance":
            a1 = greedy_a1_pick(pools, bookings, customer_id)
            if not a1:
                continue
            a1_dist = max(s["dist_from_kl_km"] for s in a1)
            slots_map = {s["slot_id"]: s for pool in pools for s in pool}
            min_d = min(max(slots_map[sid]["dist_from_kl_km"] for sid in p_ids) for p_ids in base_eval["feasible_set"])
            if min_d >= a1_dist - 0.2:
                continue
            intent["distance_km"] = round((min_d + a1_dist) / 2.0, 1)

        if stratum == "S4":
            # Force zero feasible plans cleanly via target trap
            slots_map = {s["slot_id"]: s for pool in pools for s in pool}
            if trap == "budget":
                min_p = min(sum(slots_map[sid]["price_rm"] for sid in p_ids) for p_ids in base_eval["feasible_set"])
                intent["budget_rm"] = max(10, min_p - 15)
            elif trap == "distance":
                min_d = min(max(slots_map[sid]["dist_from_kl_km"] for sid in p_ids) for p_ids in base_eval["feasible_set"])
                intent["distance_km"] = max(0.5, round(min_d - 1.0, 1))
            elif trap == "customer-overlap":
                # A window too short for the two services back to back: every plan overlaps
                length = rng.choice([60, 75, 90])
                tight_pools = bind_pools(world["slots"], cats[:2], date, w_start, w_start + length, 4)
                if any(len(p) == 0 for p in tight_pools):
                    continue
                if any(a["end_min"] <= b["start_min"] or b["end_min"] <= a["start_min"]
                       for a in tight_pools[0] for b in tight_pools[1]):
                    continue
                pools = tight_pools
                intent["services"] = cats[:2]
                intent["time_window"] = {"label": "tight_overlap", "start_min": w_start,
                                         "end_min": w_start + length, "end_day_offset": 0}
            else:  # travel-buffer unsat via tight overlapping subset
                pools = [p[:3] for p in pools]
                if any(len(p) < 2 for p in pools):
                    continue
                # Pick a tight 90-min window where 2 services cannot both fit + travel
                tight_pools = bind_pools(world["slots"], cats[:2], date, w_start, w_start + 95, 4)
                if any(len(p) == 0 for p in tight_pools):
                    continue
                pools = tight_pools
                intent["services"] = cats[:2]
                intent["time_window"] = {"label": "tight_unsat", "start_min": w_start, "end_min": w_start + 95, "end_day_offset": 0}
                intent["order_edges"] = [[0, 1]]

        final_eval = evaluate_pools(pools, intent, bookings, customer_id)
        if stratum == "S4" and len(final_eval["feasible_set"]) != 0:
            continue
        if stratum in ("S1", "S2", "S3") and len(final_eval["feasible_set"]) == 0:
            continue

        # Hard CP-SAT verification gate
        cpsat_sols = cpsat_feasible_set(pools, intent, bookings, customer_id)
        assert cpsat_sols == final_eval["feasible_set"], f"CP-SAT mismatch on {case_id}!"

        return {
            "case_id": case_id,
            "split": split,
            "stratum": stratum,
            "style_profile": STYLES[idx % len(STYLES)],
            "scale_tier": "small" if cap_k <= 4 else "scaled",
            "target_trap": trap,
            "a1_eligible": True,
            "customer_id": customer_id,
            "clock_iso": world["clock_iso"],
            "expected_status": "completed",
            "canonical_intent": intent,
            "candidate_slot_ids": [[s["slot_id"] for s in p] for p in pools],
            "existing_bookings": bookings,
            "gold": {
                "total_plans": final_eval["total_plans"],
                "feasible_count": len(final_eval["feasible_set"]),
                "reference_best_plan": final_eval["best_plan"],
                "optimal_utility": final_eval["best_utility"],
                "cp_sat_status": "agreement",
            },
        }
    raise RuntimeError(f"Failed to construct {case_id} (trap={trap})")


def build_policy_or_edge_case(world: dict, rng: random.Random, split: str, stratum: str, idx: int, variant: int = 0):
    case_id = f"{split}_{stratum}_{idx:03d}"
    customer_id = f"cust_{case_id}"
    cats = rng.sample(IN_SCOPE_CATS, 2)

    if stratum == "S5":
        edge_types = [
            ("event_relative_time", "needs_review",   "Replace explicit clock with 'after lunch' only"),
            ("bare_clock_ampm",     "needs_review",   "Use bare clock 'at 3' without AM or PM"),
            ("past_date",           "clarification",  "Request date 2025-07-10 (in the past relative to 15 July 2025)"),
            ("conflicting_order",   "needs_review",   "State contradictory sequence: A before B and B before A"),
            ("missing_date",        "clarification",  "Omit the booking date completely"),
        ]
        e_key, exp_status, directive = edge_types[idx % len(edge_types)]
        return {
            "case_id": case_id, "split": split, "stratum": "S5",
            "style_profile": STYLES[idx % len(STYLES)], "scale_tier": "policy",
            "target_trap": e_key, "a1_eligible": False,
            "customer_id": customer_id, "clock_iso": world["clock_iso"],
            "expected_status": exp_status,
            "injected_edge_condition": directive,
            "canonical_intent": {"services": cats, "date": None if e_key == "missing_date" else ("2025-07-10" if e_key == "past_date" else "2025-07-16")},
            "candidate_slot_ids": [], "existing_bookings": [],
            "gold": {"cp_sat_status": "not_applicable", "reason": e_key},
        }

    # S6: Scope & Boundary Edges
    s6_types = [
        ("outside_research_scope", "clarification", False, ["Karaoke", cats[0]], "Request Karaoke plus an in-scope service"),
        ("four_services_cap",      "clarification", False, rng.sample(IN_SCOPE_CATS, 4), "Request 4 distinct services (exceeds 3-service cap)"),
        ("fuzzy_typo_early_exit",  "clarification", False, cats, "Include one natural keyboard typo in the first service name"),
        ("midnight_end_day_offset","completed",     False, ["Badminton", "Gym"] if variant == 0 else rng.sample(IN_SCOPE_CATS, 2), "Request late-night window 21:00 to 01:30 crossing midnight"),
    ]
    e_key, exp_status, a1_elig, s_cats, directive = s6_types[idx % len(s6_types)]
    return {
        "case_id": case_id, "split": split, "stratum": "S6",
        "style_profile": STYLES[idx % len(STYLES)], "scale_tier": "boundary",
        "target_trap": e_key, "a1_eligible": a1_elig,
        "customer_id": customer_id, "clock_iso": world["clock_iso"],
        "expected_status": exp_status,
        "injected_edge_condition": directive,
        "canonical_intent": {
            "services": s_cats,
            "date": "2025-07-16",
            "time_window": {"label": "late_night", "start_min": 1260, "end_min": 1530, "end_day_offset": 1}
            if e_key == "midnight_end_day_offset" else {"label": "afternoon", "start_min": 720, "end_min": 1020, "end_day_offset": 0},
        },
        "candidate_slot_ids": [], "existing_bookings": [],
        "gold": {"cp_sat_status": "not_applicable", "reason": e_key},
    }


def spec_key(case: dict) -> str:
    """Identity of a case's request: intent fields plus injected edge condition."""
    ci = case["canonical_intent"]
    return json.dumps(
        {
            "services": ci.get("services"),
            "date": ci.get("date"),
            "time_window": ci.get("time_window"),
            "order_edges": ci.get("order_edges"),
            "budget_rm": ci.get("budget_rm"),
            "distance_km": ci.get("distance_km"),
            "any_vendor_preference": ci.get("any_vendor_preference"),
            "edge": case.get("injected_edge_condition"),
        },
        sort_keys=True,
    )


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    manifest_path = OPTION_A / "manifest.json"
    if manifest_path.exists():
        recorded = json.loads(manifest_path.read_text(encoding="utf-8"))
        later = [k for k in ("tomtom_rebuild", "four_code_rebuild", "any_vendor_fix", "accidental_run_reverted")
                 if k in recorded]
        if later:
            # Regenerating from scratch would overwrite every case file and discard the recorded
            # rebuilds and their Gemini-generated texts.
            raise SystemExit(f"cases_construct would overwrite the benchmark, which has later changes "
                             f"({', '.join(later)}); refusing to run.")
    rng = random.Random(20250715)
    world_path = SNAPSHOT
    world = json.loads(world_path.read_text(encoding="utf-8"))
    out_dir = OPTION_A
    out_dir.mkdir(parents=True, exist_ok=True)

    all_cases = {"dev": [], "test": []}
    trap_counts = Counter()
    seen: set[str] = set()
    resampled: list[str] = []

    for split, counts in STRATUM_COUNTS.items():
        for stratum, n in counts.items():
            for i in range(n):
                if stratum in ("S1", "S2"):
                    case = build_solvable_or_trap_case(world, rng, split, stratum, i + 1, trap=None)
                elif stratum in ("S3", "S4"):
                    trap = VIOLATION_TARGETS[i % len(VIOLATION_TARGETS)]
                    case = build_solvable_or_trap_case(world, rng, split, stratum, i + 1, trap=trap)
                    if split == "test":
                        trap_counts[trap] += 1
                else:
                    case = build_policy_or_edge_case(world, rng, split, stratum, i + 1)

                # Dedupe across dev+test. Re-sample duplicates with a per-case side RNG so the
                # main RNG stream (and therefore every non-duplicate case) is unchanged.
                key = spec_key(case)
                n = 0
                while key in seen:
                    n += 1
                    if n > 50:
                        raise RuntimeError(f"Could not find a unique spec for {case['case_id']}")
                    side = random.Random(f"dedupe:{case['case_id']}:{n}")
                    if stratum in ("S1", "S2"):
                        case = build_solvable_or_trap_case(world, side, split, stratum, i + 1, trap=None)
                    elif stratum in ("S3", "S4"):
                        case = build_solvable_or_trap_case(world, side, split, stratum, i + 1, trap=trap)
                    else:
                        case = build_policy_or_edge_case(world, side, split, stratum, i + 1, variant=n)
                    key = spec_key(case)
                if n:
                    resampled.append(case["case_id"])
                seen.add(key)
                all_cases[split].append(case)

    print(f"Re-sampled {len(resampled)} duplicate specs: {resampled}")

    files = {
        "dev": out_dir / "dev_40.jsonl",
        "test": out_dir / "test_200.jsonl",
        "a1_forms": out_dir / "a1_forms.jsonl",
        "gold": out_dir / "gold_reference.jsonl",
    }

    with files["a1_forms"].open("w", encoding="utf-8") as fa1, files["gold"].open("w", encoding="utf-8") as fgold:
        for split in ("dev", "test"):
            with files[split].open("w", encoding="utf-8") as fout:
                for c in all_cases[split]:
                    public_view = {k: v for k, v in c.items() if k != "gold"}
                    fout.write(json.dumps(public_view) + "\n")
                    fgold.write(json.dumps({"case_id": c["case_id"], "split": split, "canonical_intent": c["canonical_intent"], **c["gold"]}) + "\n")
                    if c["a1_eligible"]:
                        fa1.write(json.dumps({"case_id": c["case_id"], "split": split, "intent": c["canonical_intent"]}) + "\n")

    manifest = {
        "benchmark": "IARS-Option-A-v2",
        "counts": {s: len(all_cases[s]) for s in ("dev", "test")},
        "test_s3_s4_primary_traps": dict(trap_counts),
        "sha256": {
            "world_snapshot": sha256_file(world_path),
            **{name: sha256_file(p) for name, p in files.items()},
        },
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
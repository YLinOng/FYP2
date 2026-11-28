"""Correct canonical-intent labels that disagree with the generated request text.

Run from the repo root:  python -m builder.fix_label_errors
Idempotent. Edits dev/test cases, prompted files, a1_forms and gold in place, recomputes gold for any
case whose order edges or service order changed (CP-SAT cross-checked), and refreshes manifest hashes.
"""
import hashlib
import json

from builder.verify_cpsat import cpsat_feasible_set, evaluate_pools
from common.paths import OPTION_A, SNAPSHOT

BASE = OPTION_A

# Order edges that must hold, indices into the (final) services list.
EDGES = {
    "dev_S2_003": [[0, 1], [1, 2]],    # haircut, then badminton, after that gym
    "dev_S2_009": [[0, 1]],            # chain [[0,1],[1,2]] leaves 0 feasible plans; text is edited instead (TEXT_FIXES)
    "test_S1_021": [[0, 2], [1, 2]],   # swimming and badminton first, then nail
    "test_S2_015": [[0, 2], [1, 2]],   # facial and gym, then hair after that
    "test_S2_039": [[0, 1], [1, 2]],   # haircut, then gym, finally nail
}
# Services in the order the message mentions them.
SERVICES = {
    "dev_S6_003": ["Gym", "Badminton"],
    "test_S2_016": ["Hair", "Nail"],
    "test_S4_006": ["Gym", "Swimming"],
    "test_S4_024": ["Gym", "Hair"],
    "test_S6_004": ["Facial", "Karaoke"],
}
# Request-text edits where the faithful label would make a solvable case infeasible.
TEXT_FIXES = {
    "dev_S2_009": (
        "Could you help me book a manicure, followed by a game of badminton, and then a facial?",
        "Could you help me book a manicure followed by a game of badminton? I would also like a facial in the same window.",
    ),
}
# Text says "any vendor / not picky about vendor".
ANY_VENDOR = {"dev_S4_003", "test_S4_003", "test_S4_019"}


def read(p):
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def write(p, rows, ascii_):
    p.write_text("".join(json.dumps(r, ensure_ascii=ascii_) + "\n" for r in rows), encoding="utf-8")


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    manifest = json.loads((BASE / "manifest.json").read_text(encoding="utf-8"))
    if "four_code_rebuild" in manifest or "tomtom_rebuild" in manifest:
        # Its case lists predate the TomTom and four-code rebuilds (e.g. ANY_VENDOR names rebuilt cases)
        raise SystemExit("fix_label_errors is superseded: its case lists predate the 29 Nov 2026 rebuilds.")
    world = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    slots = {s["slot_id"]: s for s in world["slots"]}
    files = {k: BASE / f"{k}.jsonl" for k in
             ("dev_40", "test_200", "dev_40_prompted", "test_200_prompted", "a1_forms", "gold_reference")}
    ascii_ = {"dev_40_prompted": False, "test_200_prompted": False}
    data = {k: read(p) for k, p in files.items()}
    touched = set(EDGES) | set(SERVICES) | ANY_VENDOR | set(TEXT_FIXES)
    gold = {g["case_id"]: g for g in data["gold_reference"]}

    for name in ("dev_40", "test_200", "dev_40_prompted", "test_200_prompted"):
        for c in data[name]:
            cid = c["case_id"]
            if cid not in touched:
                continue
            ci = c["canonical_intent"]
            if cid in SERVICES and ci["services"] != SERVICES[cid]:
                perm = [ci["services"].index(s) for s in SERVICES[cid]]  # new position -> old position
                if ci.get("order_edges"):
                    raise SystemExit(f"{cid}: has edges, reorder by hand")
                ci["services"] = SERVICES[cid]
                if c.get("candidate_slot_ids"):
                    c["candidate_slot_ids"] = [c["candidate_slot_ids"][i] for i in perm]
            if cid in EDGES:
                ci["order_edges"] = EDGES[cid]
            if cid in ANY_VENDOR:
                ci["any_vendor_preference"] = True
            if cid in TEXT_FIXES and "raw_request_text" in c:
                old, new = TEXT_FIXES[cid]
                c["raw_request_text"] = c["raw_request_text"].replace(old, new)

    # propagate to a1_forms and gold canonical_intent, recompute gold where plan-affecting
    cases = {c["case_id"]: c for c in data["dev_40"] + data["test_200"]}
    for row in data["a1_forms"]:
        if row["case_id"] in touched:
            row["intent"] = cases[row["case_id"]]["canonical_intent"]
    for g in data["gold_reference"]:
        cid = g["case_id"]
        if cid not in touched:
            continue
        c = cases[cid]
        g["canonical_intent"] = c["canonical_intent"]
        if cid in ANY_VENDOR and cid not in EDGES and cid not in SERVICES:
            continue
        if not c["candidate_slot_ids"]:
            continue
        pools = [[slots[s] for s in p] for p in c["candidate_slot_ids"]]
        ev = evaluate_pools(pools, c["canonical_intent"], c["existing_bookings"], c["customer_id"])
        assert cpsat_feasible_set(pools, c["canonical_intent"], c["existing_bookings"], c["customer_id"]) == ev["feasible_set"], cid
        old = (g["feasible_count"], g["reference_best_plan"], g["optimal_utility"])
        g.update(total_plans=ev["total_plans"], feasible_count=len(ev["feasible_set"]),
                 reference_best_plan=ev["best_plan"], optimal_utility=ev["best_utility"])
        print(f"{cid}: feasible {old[0]} -> {g['feasible_count']}, best {old[1]} -> {g['reference_best_plan']}, "
              f"utility {old[2]} -> {g['optimal_utility']}")
        if c["stratum"] in ("S1", "S2", "S3") and g["feasible_count"] == 0:
            print(f"  !! {cid} is now unsolvable but expected solvable")

    for k, p in files.items():
        write(p, data[k], ascii_.get(k, True))

    m = json.loads((BASE / "manifest.json").read_text(encoding="utf-8"))
    m["sha256"].update(dev=sha(files["dev_40"]), test=sha(files["test_200"]), a1_forms=sha(files["a1_forms"]),
                       gold=sha(files["gold_reference"]), dev_prompted=sha(files["dev_40_prompted"]),
                       test_prompted=sha(files["test_200_prompted"]))
    (BASE / "manifest.json").write_text(json.dumps(m, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()

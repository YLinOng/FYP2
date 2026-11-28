"""Recompute gold labels for the existing cases with the TomTom travel model.

Run from the repo root:
    python -m builder.relabel_tomtom            # dry run: report every change, write nothing
    python -m builder.relabel_tomtom --write    # apply

Cases, candidate pools, bookings and request texts are not changed; only each gold row's
total_plans / feasible_count / reference_best_plan / optimal_utility are recomputed with
builder.verify_cpsat (TomTom minutes and road km), CP-SAT cross-checked. Before writing, the
previous gold file is copied to data/option_a/history/ (never overwritten) with its SHA-256.
The write is refused if a stratum loses its defining property (S1-S3 solvable, S4 unsolvable)
or a trap no longer produces its violation, unless --allow-stratum-changes is given.
"""
import argparse
import hashlib
import json
import sys

from builder.verify_cpsat import cpsat_feasible_set, evaluate_pools, travel_matrix_info
from common.paths import OPTION_A, SNAPSHOT

HISTORY = OPTION_A / "history"
FILES = ("dev_40", "test_200", "dev_40_prompted", "test_200_prompted", "a1_forms", "gold_reference")
MANIFEST_KEYS = {"dev_40": "dev", "test_200": "test", "a1_forms": "a1_forms", "gold_reference": "gold",
                 "dev_40_prompted": "dev_prompted", "test_200_prompted": "test_prompted"}


def read(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def relabel():
    world = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    info = travel_matrix_info()
    if info["snapshot_version"] != world["snapshot_version"]:
        raise SystemExit(f"Matrix snapshot {info['snapshot_version']!r} != world {world['snapshot_version']!r}")
    slots = {s["slot_id"]: s for s in world["slots"]}
    cases = {c["case_id"]: c for name in ("dev_40", "test_200") for c in read(OPTION_A / f"{name}.jsonl")}
    gold = read(OPTION_A / "gold_reference.jsonl")

    changes, problems = [], []
    for g in gold:
        c = cases[g["case_id"]]
        if not c.get("candidate_slot_ids"):
            continue
        pools = [[slots[s] for s in p] for p in c["candidate_slot_ids"]]
        intent, bookings, customer = c["canonical_intent"], c["existing_bookings"], c["customer_id"]
        ev = evaluate_pools(pools, intent, bookings, customer)
        if cpsat_feasible_set(pools, intent, bookings, customer) != ev["feasible_set"]:
            raise SystemExit(f"CP-SAT disagrees with enumeration on {g['case_id']}")
        new = dict(total_plans=ev["total_plans"], feasible_count=len(ev["feasible_set"]),
                   reference_best_plan=ev["best_plan"], optimal_utility=ev["best_utility"])
        old = {k: g[k] for k in new}
        if old != new:
            changes.append((g["case_id"], old, new))
        g.update(new)

        stratum, trap = c["stratum"], c.get("target_trap")
        if stratum in ("S1", "S2", "S3") and new["feasible_count"] == 0:
            problems.append(f"{g['case_id']} ({stratum}) is now unsolvable")
        if stratum == "S4" and new["feasible_count"] != 0:
            problems.append(f"{g['case_id']} (S4, trap {trap}) is now solvable")
        if stratum in ("S3", "S4") and trap and not any(trap in labels for labels in ev["labels"].values()):
            problems.append(f"{g['case_id']} ({stratum}) no plan has its trap violation {trap!r}")
    return gold, changes, problems, info


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true", help="apply the new labels")
    parser.add_argument("--allow-stratum-changes", action="store_true")
    args = parser.parse_args(argv)

    gold, changes, problems, info = relabel()
    for cid, old, new in changes:
        diff = ", ".join(f"{k} {old[k]} -> {new[k]}" for k in new if old[k] != new[k])
        print(f"{cid}: {diff}")
    print(f"\n{len(changes)} of {len(gold)} gold rows change under {info['profile']}.")
    for p in problems:
        print(f"  !! {p}")
    if not args.write:
        print("Dry run: nothing written. Re-run with --write to apply.")
        return 0
    if problems and not args.allow_stratum_changes:
        print("Refusing to write: strata/traps changed (see !! lines). Use --allow-stratum-changes to override.")
        return 1
    if not changes:
        print("Nothing to write: gold already matches.")
        return 0

    gold_path = OPTION_A / "gold_reference.jsonl"
    old_sha = sha(gold_path)
    HISTORY.mkdir(exist_ok=True)
    copy = HISTORY / f"gold_reference.before-tomtom-relabel.{old_sha[:12]}.jsonl"
    if not copy.exists():
        with copy.open("xb") as fh:  # exclusive create: never overwrite a kept copy
            fh.write(gold_path.read_bytes())
        with (HISTORY / "SHA256SUMS").open("a", encoding="utf-8") as fh:
            fh.write(f"{old_sha}  {copy.name}\n")
    gold_path.write_text("".join(json.dumps(g) + "\n" for g in gold), encoding="utf-8")

    manifest_path = OPTION_A / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["sha256"].update({MANIFEST_KEYS[name]: sha(OPTION_A / f"{name}.jsonl") for name in FILES})
    manifest["travel_model"] = {**info, "matrix_sha256": sha(OPTION_A.parent / "travel_matrix" / "tomtom_matrix.json")}
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Wrote {gold_path.name} ({old_sha[:12]} -> {sha(gold_path)[:12]}); previous copy kept as history/{copy.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

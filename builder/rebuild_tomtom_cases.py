"""Rebuild the cases the TomTom travel model made unsolvable, and normalise dev_S6_002.

Run from the repo root:
    python -m builder.rebuild_tomtom_cases            # dry run: show the new specs, no Gemini, no writes
    python -m builder.rebuild_tomtom_cases --write    # generate request texts with Gemini and write

REBUILD: test cases meant to be solvable (S1-S3) that have no feasible plan under TomTom travel.
Each keeps its case ID, stratum, trap and style; a new spec is drawn with a per-case side RNG
(builder.cases_construct, TomTom-based builder.verify_cpsat), unique across dev+test, and its
request text is regenerated with builder.generate_prompts (same prompt, model and audit).

NORMALISE: dev_S6_002's text was corrected by the owner (typo removed), so it becomes an ordinary
solvable case (expected 'completed', no trap) with candidate slots and TomTom gold. Its text is kept.

Every file is copied to data/option_a/history/<label>/ with SHA256SUMS before anything is written.
"""
import argparse
import hashlib
import json
import random
import sys
import time

from builder.cases_construct import bind_pools, build_solvable_or_trap_case, make_decoys, spec_key
from builder.verify_cpsat import cpsat_feasible_set, evaluate_pools
from common.paths import OPTION_A, SNAPSHOT

REBUILD = ("test_S1_009", "test_S1_033", "test_S2_021", "test_S3_009")
NORMALISE = "dev_S6_002"
HISTORY = OPTION_A / "history"
FILES = ("dev_40", "test_200", "dev_40_prompted", "test_200_prompted", "a1_forms", "gold_reference")
ASCII = {"dev_40_prompted": False, "test_200_prompted": False}


def read(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def write(path, rows, ascii_):
    path.write_text("".join(json.dumps(r, ensure_ascii=ascii_) + "\n" for r in rows), encoding="utf-8")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def gold_row(case, ev):
    return {"case_id": case["case_id"], "split": case["split"], "canonical_intent": case["canonical_intent"],
            "total_plans": ev["total_plans"], "feasible_count": len(ev["feasible_set"]),
            "reference_best_plan": ev["best_plan"], "optimal_utility": ev["best_utility"],
            "cp_sat_status": "agreement"}


def checked_eval(case, slots):
    pools = [[slots[s] for s in p] for p in case["candidate_slot_ids"]]
    args = (pools, case["canonical_intent"], case["existing_bookings"], case["customer_id"])
    ev = evaluate_pools(*args)
    if cpsat_feasible_set(*args) != ev["feasible_set"]:
        raise SystemExit(f"CP-SAT disagrees with enumeration on {case['case_id']}")
    return ev


def rebuild_case(world, old, other_specs):
    _, stratum, idx = old["case_id"].split("_")
    for n in range(1, 51):
        side = random.Random(f"tomtom-rebuild:{old['case_id']}:{n}")
        case = build_solvable_or_trap_case(world, side, old["split"], stratum, int(idx), trap=old.get("target_trap"))
        if spec_key(case) not in other_specs:
            case.pop("gold")
            return case
    raise SystemExit(f"Could not find a unique solvable spec for {old['case_id']}")


def normalise_case(world, case):
    ci = case["canonical_intent"]
    tw = ci["time_window"]
    pools = bind_pools(world["slots"], ci["services"], ci["date"], tw["start_min"], tw["end_min"], 4)
    case.update(
        target_trap=None, expected_status="completed", a1_eligible=True, scale_tier="small",
        injected_edge_condition=None,
        candidate_slot_ids=[[s["slot_id"] for s in p] for p in pools],
        existing_bookings=make_decoys(pools, case["customer_id"], case["case_id"]),
    )
    case["canonical_intent"] = {**ci, "order_edges": [], "budget_rm": None, "distance_km": None,
                                "any_vendor_preference": False}
    return case


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)
    manifest = json.loads((OPTION_A / "manifest.json").read_text(encoding="utf-8"))
    if "tomtom_rebuild" in manifest:
        # One-time step, already applied; its case list predates later rebuilds (test_S3_009 was
        # rebuilt again by rebuild_four_code_traps), so a rerun would overwrite newer cases.
        raise SystemExit("rebuild_tomtom_cases was already applied (manifest 'tomtom_rebuild'); refusing to rerun.")

    world = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    slots = {s["slot_id"]: s for s in world["slots"]}
    data = {name: read(OPTION_A / f"{name}.jsonl") for name in FILES}
    public = {c["case_id"]: c for c in data["dev_40"] + data["test_200"]}
    other_specs = {spec_key(c) for cid, c in public.items() if cid not in REBUILD}

    new_cases, new_gold = {}, {}
    for cid in REBUILD:
        case = rebuild_case(world, public[cid], other_specs)
        other_specs.add(spec_key(case))
        new_cases[cid], new_gold[cid] = case, gold_row(case, checked_eval(case, slots))
    norm = normalise_case(world, dict(public[NORMALISE]))
    ev = checked_eval(norm, slots)
    if not ev["feasible_set"]:
        raise SystemExit(f"{NORMALISE} has no feasible plan with its candidate slots")
    new_cases[NORMALISE], new_gold[NORMALISE] = norm, gold_row(norm, ev)

    for cid, case in new_cases.items():
        ci, g = case["canonical_intent"], new_gold[cid]
        print(f"{cid} [{case['stratum']}, trap={case['target_trap']}, style={case['style_profile']}] "
              f"services={ci['services']} date={ci['date']} window={ci['time_window']['start_min']}-{ci['time_window']['end_min']} "
              f"edges={ci['order_edges']} budget={ci['budget_rm']} distance={ci['distance_km']} any_vendor={ci['any_vendor_preference']} "
              f"| plans={g['total_plans']} feasible={g['feasible_count']}")
    if not args.write:
        print("Dry run: nothing written, Gemini not called. Re-run with --write.")
        return 0

    from builder.generate_prompts import GEMINI_MODEL, audit_text, call_llm, format_payload

    def generate(cid, payload):
        # Same retry policy as builder.generate_prompts.process_split
        for attempt in range(6):
            try:
                return call_llm(payload)
            except Exception as exc:
                wait = 5 * 2 ** attempt
                print(f"  [{cid}] attempt {attempt + 1} failed: {type(exc).__name__}: {exc} (retry in {wait}s)")
                time.sleep(wait)
        raise SystemExit(f"Generation failed for {cid}; nothing written")

    prompted = {}
    for cid in REBUILD:
        case = new_cases[cid]
        result = generate(cid, format_payload(case))
        text = result["raw_request_text"].strip()
        flags = audit_text(case, text)
        prompted[cid] = {**case, "raw_request_text": text, "generator_notes": {
            "expressed_constraints": result.get("expressed_constraints", []),
            "unexpressed_or_ambiguous_elements": result.get("unexpressed_or_ambiguous_elements", []),
            "auto_audit_flags": flags, "generator_model": GEMINI_MODEL,
            "rebuilt_for": "tomtom-v1-car-no-traffic-v1"}}
        print(f"{cid} | flags={flags}\n  {text}")
    old_prompted = {r["case_id"]: r for r in data["dev_40_prompted"]}[NORMALISE]
    prompted[NORMALISE] = {**new_cases[NORMALISE], "raw_request_text": old_prompted["raw_request_text"],
                           "generator_notes": {**old_prompted.get("generator_notes", {}),
                                               "label_note": "typo removed by owner; relabelled as an ordinary solvable case"}}

    # Keep a copy of every file before changing it
    stamp = hashlib.sha256(b"".join(sha(OPTION_A / f"{n}.jsonl").encode() for n in FILES)).hexdigest()[:12]
    folder = HISTORY / f"before-tomtom-rebuild-{stamp}"
    folder.mkdir(parents=True, exist_ok=False)
    sums = []
    for name in (*FILES, "manifest"):
        src = OPTION_A / (f"{name}.jsonl" if name != "manifest" else "manifest.json")
        with (folder / src.name).open("xb") as fh:
            fh.write(src.read_bytes())
        sums.append(f"{sha(src)}  {src.name}\n")
    (folder / "SHA256SUMS").write_text("".join(sums), encoding="utf-8")

    def replace(rows, make):
        return [make(r) if r["case_id"] in new_cases else r for r in rows]

    data["dev_40"] = replace(data["dev_40"], lambda r: new_cases[r["case_id"]])
    data["test_200"] = replace(data["test_200"], lambda r: new_cases[r["case_id"]])
    data["dev_40_prompted"] = replace(data["dev_40_prompted"], lambda r: prompted[r["case_id"]])
    data["test_200_prompted"] = replace(data["test_200_prompted"], lambda r: prompted[r["case_id"]])
    data["gold_reference"] = replace(data["gold_reference"], lambda r: new_gold[r["case_id"]])
    forms = {r["case_id"]: r for r in data["a1_forms"]}
    for cid, case in new_cases.items():
        forms[cid] = {"case_id": cid, "split": case["split"], "intent": case["canonical_intent"]}
    order = [c["case_id"] for c in data["dev_40"] + data["test_200"] if c.get("a1_eligible")]
    data["a1_forms"] = [forms[cid] for cid in order]
    for name in FILES:
        write(OPTION_A / f"{name}.jsonl", data[name], ASCII.get(name, True))

    manifest_path = OPTION_A / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    keys = {"dev_40": "dev", "test_200": "test", "a1_forms": "a1_forms", "gold_reference": "gold",
            "dev_40_prompted": "dev_prompted", "test_200_prompted": "test_prompted"}
    manifest["sha256"].update({keys[n]: sha(OPTION_A / f"{n}.jsonl") for n in FILES})
    manifest.setdefault("tomtom_rebuild", {}).update(
        rebuilt=list(REBUILD), normalised=[NORMALISE], previous_files=f"history/{folder.name}",
        regeneration_model=GEMINI_MODEL)
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Wrote {len(FILES)} files; previous copies in history/{folder.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

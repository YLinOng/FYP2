"""Move the Option A cases onto world snapshot v3 (real shops): relabel all, rebuild only broken traps.

Run from the repo root (after builder.build_world --install and builder.tomtom_matrix --fetch):
    python -m builder.relabel_world_v3            # dry run: relabel, list broken cases and their new specs, no Gemini
    python -m builder.relabel_world_v3 --write    # generate texts for the rebuilt cases with Gemini and write

User decision (29 Nov 2026): keep each case's request text and canonical intent, and rebuild only the
cases whose trap no longer works on the new world.

RELABEL. A case's candidate pools are bound again from the v3 slots with its own intent (services,
date, time window) and its original pool size (the midnight cases use their cap of 8), the same way
builder.cases_construct.bind_pools built them. Gold is recomputed with builder.verify_cpsat (4 codes,
TomTom matrix), CP-SAT cross-checked. Texts, intents, traps and styles do not change.

BROKEN means the case no longer meets the rule it was built with (builder.cases_construct):
  - S1, S2, S3 and the completed S6 cases need a feasible plan; S4 needs none
  - S3/S4: some plan must carry the trap code
  - S3 customer-overlap, budget and distance: A1's earliest-slot plan must carry the trap code
REBUILD. A broken case keeps its case ID, stratum, trap and style and gets a new spec (side RNG,
unique across dev+test) and a new Gemini text (builder.generate_prompts, same prompt and model,
cached in results/ so an interrupted run resumes). A broken midnight case keeps its services, date and
01:30 end, and the start moves earlier as in builder.fix_midnight_cases.
Every file is copied to data/option_a/history/<label>/ with SHA256SUMS before anything is written.
"""
import argparse
import hashlib
import json
import random
import sys
import time
from collections import Counter

from builder.cases_construct import bind_pools, build_solvable_or_trap_case, greedy_a1_pick, make_decoys, spec_key
from builder.fix_midnight_cases import CAP_K as MIDNIGHT_CAP, TRAP as MIDNIGHT, fix_case
from builder.rebuild_tomtom_cases import ASCII, FILES, HISTORY, checked_eval, gold_row, read, sha, write
from builder.verify_cpsat import classify_plan, travel_matrix_info
from common.paths import OPTION_A, RESULTS, SNAPSHOT, TRAVEL_MATRIX

WORLD_VERSION = "booking-benchmark-v3"
CACHE = RESULTS / "world_v3_rebuild_texts.jsonl"
A1_TRAPS = {"customer-overlap", "budget", "distance"}


def rebind(case, world):
    """Bind the case's own intent to the v3 slots with its original pool size."""
    ci = case["canonical_intent"]
    tw = ci["time_window"]
    cap = MIDNIGHT_CAP if case.get("target_trap") == MIDNIGHT else max(len(p) for p in case["candidate_slot_ids"])
    pools = bind_pools(world["slots"], ci["services"], ci["date"], tw["start_min"], tw["end_min"], cap)
    return {**case, "candidate_slot_ids": [[s["slot_id"] for s in p] for p in pools],
            "existing_bookings": make_decoys(pools, case["customer_id"], case["case_id"])}, cap


def broken_reason(case, ev, slots):
    stratum, trap = case["stratum"], case.get("target_trap")
    feasible = len(ev["feasible_set"])
    if any(not p for p in case["candidate_slot_ids"]):
        return "a service has no candidate slot"
    if stratum == "S4":
        if feasible:
            return "S4 case now has a feasible plan"
    elif not feasible:
        return f"{stratum} case has no feasible plan"
    if stratum in ("S3", "S4") and trap and not any(trap in labels for labels in ev["labels"].values()):
        return f"no plan carries its trap {trap!r}"
    if stratum == "S3" and trap in A1_TRAPS:
        pools = [[slots[s] for s in p] for p in case["candidate_slot_ids"]]
        a1 = greedy_a1_pick(pools, [], case["customer_id"])
        if trap not in classify_plan(a1, case["canonical_intent"], [], case["customer_id"]):
            return f"A1's earliest-slot plan no longer carries {trap!r}"
    return None


def rebuild(case, world, taken):
    _, stratum, idx = case["case_id"].split("_")
    if case.get("target_trap") == MIDNIGHT:
        return fix_case(world, case, {s["slot_id"]: s for s in world["slots"]})[0]
    for n in range(1, 51):
        side = random.Random(f"world-v3-rebuild:{case['case_id']}:{n}")
        try:
            new = build_solvable_or_trap_case(world, side, case["split"], stratum, int(idx), trap=case.get("target_trap"))
        except RuntimeError:
            continue
        if spec_key(new) not in taken:
            new.pop("gold")
            return new
    raise SystemExit(f"Could not build a unique replacement for {case['case_id']}")


def load_cache():
    if not CACHE.exists():
        return {}
    rows = [json.loads(line) for line in CACHE.read_text(encoding="utf-8").splitlines() if line.strip()]
    return {(r["case_id"], r["spec"]): r for r in rows}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)

    world = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    info = travel_matrix_info()
    if world["snapshot_version"] != WORLD_VERSION or info["snapshot_version"] != WORLD_VERSION:
        raise SystemExit(f"Need world and matrix {WORLD_VERSION}; got world {world['snapshot_version']!r}, "
                         f"matrix {info['snapshot_version']!r}")
    n_vendors = len(world["vendors"])
    if info["pairs"] != n_vendors * (n_vendors - 1):
        raise SystemExit(f"Matrix has {info['pairs']} pairs, expected {n_vendors * (n_vendors - 1)}; finish the fetch first")
    manifest = json.loads((OPTION_A / "manifest.json").read_text(encoding="utf-8"))
    if "world_v3" in manifest:
        raise SystemExit("relabel_world_v3 was already applied (manifest 'world_v3'); refusing to rerun.")

    slots = {s["slot_id"]: s for s in world["slots"]}
    data = {name: read(OPTION_A / f"{name}.jsonl") for name in FILES}
    cases = data["dev_40"] + data["test_200"]

    relabelled, gold, broken, caps = {}, {}, {}, {}
    for case in cases:
        if not case.get("candidate_slot_ids"):
            continue  # S5 and the scope/cap/typo S6 cases have no slots: nothing to relabel
        new, caps[case["case_id"]] = rebind(case, world)
        ev = checked_eval(new, slots)
        relabelled[case["case_id"]], gold[case["case_id"]] = new, gold_row(new, ev)
        if (reason := broken_reason(new, ev, slots)):
            broken[case["case_id"]] = reason

    taken = {spec_key(c) for c in cases if c["case_id"] not in broken}
    rebuilt, problems = {}, []
    for cid in sorted(broken):
        new = rebuild(relabelled[cid], world, taken)
        taken.add(spec_key(new))
        ev = checked_eval(new, slots)
        if (reason := broken_reason(new, ev, slots)):
            problems.append(f"{cid}: rebuilt case still broken ({reason})")
        rebuilt[cid], gold[cid] = new, gold_row(new, ev)
        ci = new["canonical_intent"]
        print(f"REBUILD {cid} [{new['stratum']}, trap={new.get('target_trap')}] {broken[cid]} -> "
              f"services={ci['services']} date={ci['date']} window={ci['time_window']['start_min']}-"
              f"{ci['time_window']['end_min']} edges={ci.get('order_edges')} budget={ci.get('budget_rm')} "
              f"distance={ci.get('distance_km')} | plans={gold[cid]['total_plans']} feasible={gold[cid]['feasible_count']}")

    kept = [cid for cid in relabelled if cid not in broken]
    by_stratum = Counter(relabelled[cid]["stratum"] for cid in broken)
    print(f"\n{len(relabelled)} cases with slots relabelled; {len(kept)} keep their text, {len(broken)} broken "
          f"({dict(sorted(by_stratum.items()))}).")
    reasons = Counter(r.split(" (")[0] for r in broken.values())
    for reason, n in reasons.most_common():
        print(f"  {n:3d}  {reason}")
    small = [cid for cid in kept if any(len(p) < 3 for p in relabelled[cid]["candidate_slot_ids"])]
    print(f"Kept cases with a pool under 3 slots (allowed, not broken): {len(small)}")
    for p in problems:
        print(f"  !! {p}")
    if problems:
        print("Refusing to continue: fix the cases above first.")
        return 1
    if not args.write:
        print("Dry run: nothing written, Gemini not called. Re-run with --write.")
        return 0

    from builder.generate_prompts import GEMINI_MODEL, audit_text, call_llm, format_payload
    cache = load_cache()
    RESULTS.mkdir(exist_ok=True)
    prompted = {}
    old_prompted = {r["case_id"]: r for r in data["dev_40_prompted"] + data["test_200_prompted"]}
    for cid in kept:  # same text and notes, new pools
        prompted[cid] = {**relabelled[cid], "raw_request_text": old_prompted[cid]["raw_request_text"],
                         "generator_notes": old_prompted[cid].get("generator_notes", {})}
    for cid, case in rebuilt.items():
        key = (cid, spec_key(case))
        if key not in cache:
            for attempt in range(6):  # same retry policy as builder.generate_prompts.process_split
                try:
                    result = call_llm(format_payload(case))
                    break
                except Exception as exc:
                    wait = 5 * 2 ** attempt
                    print(f"  [{cid}] attempt {attempt + 1} failed: {type(exc).__name__}: {exc} (retry in {wait}s)")
                    time.sleep(wait)
            else:
                raise SystemExit(f"Generation failed for {cid}; cached texts kept in {CACHE}, nothing else written")
            row = {"case_id": cid, "spec": key[1], "model": GEMINI_MODEL, "result": result}
            with CACHE.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            cache[key] = row
        result = cache[key]["result"]
        text = result["raw_request_text"].strip()
        flags = audit_text(case, text)
        prompted[cid] = {**case, "raw_request_text": text, "generator_notes": {
            "expressed_constraints": result.get("expressed_constraints", []),
            "unexpressed_or_ambiguous_elements": result.get("unexpressed_or_ambiguous_elements", []),
            "auto_audit_flags": flags, "generator_model": cache[key]["model"], "rebuilt_for": WORLD_VERSION}}
        print(f"{cid} | flags={flags} | {text}")

    stamp = hashlib.sha256(b"".join(sha(OPTION_A / f"{n}.jsonl").encode() for n in FILES)).hexdigest()[:12]
    folder = HISTORY / f"before-world-v3-{stamp}"
    folder.mkdir(parents=True, exist_ok=False)
    sums = []
    for src in [OPTION_A / f"{n}.jsonl" for n in FILES] + [OPTION_A / "manifest.json"]:
        with (folder / src.name).open("xb") as fh:  # exclusive create: never overwrite a kept copy
            fh.write(src.read_bytes())
        sums.append(f"{sha(src)}  {src.name}\n")
    (folder / "SHA256SUMS").write_text("".join(sums), encoding="utf-8")

    new_cases = {**relabelled, **rebuilt}

    def replace(rows, table):
        return [table[r["case_id"]] if r["case_id"] in table else r for r in rows]

    data["dev_40"] = replace(data["dev_40"], new_cases)
    data["test_200"] = replace(data["test_200"], new_cases)
    data["dev_40_prompted"] = replace(data["dev_40_prompted"], prompted)
    data["test_200_prompted"] = replace(data["test_200_prompted"], prompted)
    data["gold_reference"] = replace(data["gold_reference"], gold)
    forms = {r["case_id"]: r for r in data["a1_forms"]}
    for cid in rebuilt:
        forms[cid] = {"case_id": cid, "split": rebuilt[cid]["split"], "intent": rebuilt[cid]["canonical_intent"]}
    data["a1_forms"] = [forms[c["case_id"]] for c in data["dev_40"] + data["test_200"] if c.get("a1_eligible")]
    for name in FILES:
        write(OPTION_A / f"{name}.jsonl", data[name], ASCII.get(name, True))

    keys = {"dev_40": "dev", "test_200": "test", "a1_forms": "a1_forms", "gold_reference": "gold",
            "dev_40_prompted": "dev_prompted", "test_200_prompted": "test_prompted"}
    manifest["sha256"].update({keys[n]: sha(OPTION_A / f"{n}.jsonl") for n in FILES})
    manifest["sha256"]["world_snapshot"] = sha(SNAPSHOT)
    manifest["travel_model"] = {**info, "matrix_sha256": sha(TRAVEL_MATRIX)}
    manifest["test_s3_s4_primary_traps"] = dict(Counter(
        c["target_trap"] for c in data["test_200"] if c["stratum"] in ("S3", "S4")))
    manifest["world_v3"] = {
        "snapshot_version": WORLD_VERSION, "relabelled": sorted(kept),
        "rebuilt": {cid: {"trap": rebuilt[cid].get("target_trap"), "reason": broken[cid]} for cid in sorted(rebuilt)},
        "pool_caps": caps, "previous_files": f"history/{folder.name}", "regeneration_model": GEMINI_MODEL}
    (OPTION_A / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Wrote {len(FILES)} files; previous copies in history/{folder.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Give the midnight-window cases (S6 midnight_end_day_offset) an eligible window and candidate slots.

Run from the repo root:
    python -m builder.fix_midnight_cases            # dry run: chosen windows and plan counts, no Gemini
    python -m builder.fix_midnight_cases --write    # regenerate changed texts with Gemini and write

These cases expect 'completed' but had no candidate slots, so no system could answer them. Each
keeps its services, date and the next-day end 01:30 (the boundary being tested); the start is the
latest of 21:00, 20:30, ... 18:00 at which every service has slots inside the window and a feasible
plan exists (4 codes, TomTom travel, CP-SAT cross-checked). Only Gym and Badminton have slots after
21:00, so other services need an earlier start. A case whose window is unchanged keeps its text;
the others get a new text from builder.generate_prompts (cached in results/ for resume).
Every file is copied to data/option_a/history/<label>/ with SHA256SUMS before anything is written.
"""
import argparse
import hashlib
import json
import sys
import time

from builder.cases_construct import bind_pools, make_decoys
from builder.rebuild_tomtom_cases import ASCII, FILES, HISTORY, checked_eval, gold_row, read, sha, write
from common.paths import OPTION_A, RESULTS, SNAPSHOT

TRAP = "midnight_end_day_offset"
END_MIN = 1530          # 01:30 the next day
STARTS = range(1260, 1079, -30)
CAP_K = 8
CACHE = RESULTS / "midnight_fix_texts.jsonl"


def hhmm(minutes):
    return f"{minutes // 60 % 24:02d}:{minutes % 60:02d}"


def fix_case(world, case, slots):
    ci = case["canonical_intent"]
    for start in STARTS:
        pools = bind_pools(world["slots"], ci["services"], ci["date"], start, END_MIN, CAP_K)
        if any(not p for p in pools):
            continue
        new = {**case,
               "expected_status": "completed",
               "injected_edge_condition": f"Request late-night window {hhmm(start)} to {hhmm(END_MIN)} crossing midnight",
               "candidate_slot_ids": [[s["slot_id"] for s in p] for p in pools],
               "existing_bookings": make_decoys(pools, case["customer_id"], case["case_id"]),
               "canonical_intent": {"services": ci["services"], "date": ci["date"],
                                    "time_window": {"label": "late_night", "start_min": start, "end_min": END_MIN,
                                                    "end_day_offset": 1},
                                    "order_edges": [], "budget_rm": None, "distance_km": None,
                                    "any_vendor_preference": False}}
        ev = checked_eval(new, slots)
        if ev["feasible_set"]:
            return new, ev
    raise SystemExit(f"{case['case_id']}: no start between 18:00 and 21:00 gives a feasible plan")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)

    world = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    slots = {s["slot_id"]: s for s in world["slots"]}
    data = {name: read(OPTION_A / f"{name}.jsonl") for name in FILES}
    old = {c["case_id"]: c for c in data["dev_40"] + data["test_200"] if c.get("target_trap") == TRAP}
    if all(c.get("candidate_slot_ids") for c in old.values()):
        print("Nothing to do: every midnight case already has candidate slots.")
        return 0

    new_cases, new_gold, regenerate = {}, {}, []
    for cid, case in old.items():
        new, ev = fix_case(world, case, slots)
        new_cases[cid], new_gold[cid] = new, gold_row(new, ev)
        moved = new["canonical_intent"]["time_window"]["start_min"] != case["canonical_intent"]["time_window"]["start_min"]
        if moved:
            regenerate.append(cid)
        tw = new["canonical_intent"]["time_window"]
        print(f"{cid} {new['canonical_intent']['services']}: window {hhmm(tw['start_min'])}-{hhmm(tw['end_min'])} (+1 day)"
              f"{' (start moved from 21:00)' if moved else ' (unchanged)'} | slots per service "
              f"{[len(p) for p in new['candidate_slot_ids']]} | plans={ev['total_plans']} feasible={len(ev['feasible_set'])}")
    if not args.write:
        print(f"Dry run: nothing written, Gemini not called ({len(regenerate)} texts would be regenerated).")
        return 0

    from builder.generate_prompts import GEMINI_MODEL, audit_text, call_llm, format_payload
    cache = {}
    if CACHE.exists():
        cache = {(r["case_id"], r["edge"]): r for r in map(json.loads, CACHE.read_text(encoding="utf-8").splitlines())}
    RESULTS.mkdir(exist_ok=True)
    old_prompted = {r["case_id"]: r for r in data["dev_40_prompted"] + data["test_200_prompted"]}
    prompted = {}
    for cid, case in new_cases.items():
        if cid not in regenerate:
            notes = {**old_prompted[cid].get("generator_notes", {}), "label_note": "candidate slots added; window unchanged"}
            prompted[cid] = {**case, "raw_request_text": old_prompted[cid]["raw_request_text"], "generator_notes": notes}
            continue
        key = (cid, case["injected_edge_condition"])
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
            row = {"case_id": cid, "edge": key[1], "model": GEMINI_MODEL, "result": result}
            with CACHE.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            cache[key] = row
        result = cache[key]["result"]
        text = result["raw_request_text"].strip()
        flags = audit_text(case, text)
        prompted[cid] = {**case, "raw_request_text": text, "generator_notes": {
            "expressed_constraints": result.get("expressed_constraints", []),
            "unexpressed_or_ambiguous_elements": result.get("unexpressed_or_ambiguous_elements", []),
            "auto_audit_flags": flags, "generator_model": cache[key]["model"], "rebuilt_for": "eligible-midnight-window"}}
        print(f"{cid} | flags={flags} | {text}")

    stamp = hashlib.sha256(b"".join(sha(OPTION_A / f"{n}.jsonl").encode() for n in FILES)).hexdigest()[:12]
    folder = HISTORY / f"before-midnight-fix-{stamp}"
    folder.mkdir(parents=True, exist_ok=False)
    sums = []
    for src in [OPTION_A / f"{n}.jsonl" for n in FILES] + [OPTION_A / "manifest.json"]:
        with (folder / src.name).open("xb") as fh:  # exclusive create: never overwrite a kept copy
            fh.write(src.read_bytes())
        sums.append(f"{sha(src)}  {src.name}\n")
    (folder / "SHA256SUMS").write_text("".join(sums), encoding="utf-8")

    def replace(rows, table):
        return [table[r["case_id"]] if r["case_id"] in table else r for r in rows]

    data["dev_40"] = replace(data["dev_40"], new_cases)
    data["test_200"] = replace(data["test_200"], new_cases)
    data["dev_40_prompted"] = replace(data["dev_40_prompted"], prompted)
    data["test_200_prompted"] = replace(data["test_200_prompted"], prompted)
    data["gold_reference"] = replace(data["gold_reference"], new_gold)
    for name in ("dev_40", "test_200", "dev_40_prompted", "test_200_prompted", "gold_reference"):
        write(OPTION_A / f"{name}.jsonl", data[name], ASCII.get(name, True))

    manifest_path = OPTION_A / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    keys = {"dev_40": "dev", "test_200": "test", "a1_forms": "a1_forms", "gold_reference": "gold",
            "dev_40_prompted": "dev_prompted", "test_200_prompted": "test_prompted"}
    manifest["sha256"].update({keys[n]: sha(OPTION_A / f"{n}.jsonl") for n in FILES})
    manifest["midnight_fix"] = {
        "cases": {cid: hhmm(c["canonical_intent"]["time_window"]["start_min"]) for cid, c in new_cases.items()},
        "texts_regenerated": regenerate, "previous_files": f"history/{folder.name}", "regeneration_model": GEMINI_MODEL}
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Wrote 5 files; previous copies in history/{folder.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

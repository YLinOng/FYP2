"""Rebuild the S3/S4 trap cases that relied on existing bookings, using the 4 active codes.

Run from the repo root:
    python -m builder.rebuild_four_code_traps            # dry run: new trap assignment and specs, no Gemini
    python -m builder.rebuild_four_code_traps --write    # generate request texts with Gemini and write

On 29 Nov 2026 the user dropped staff-overlap and resource-overlap and decided existing bookings
are never read (customer-overlap = two services of the same plan overlap). Every S3/S4 case whose
trap was staff-overlap, resource-overlap or booking-based customer-overlap is rebuilt: it keeps its
case ID, stratum and style, gets a trap from the 4 codes (balanced within its split and stratum),
a new spec unique across dev+test, and a request text from builder.generate_prompts (same prompt,
model and audit). Generated texts are cached in results/ so an interrupted run resumes.
Every file is copied to data/option_a/history/<label>/ with SHA256SUMS before anything is written.
"""
import argparse
import hashlib
import json
import random
import sys
import time
from collections import Counter

from builder.cases_construct import VIOLATION_TARGETS, build_solvable_or_trap_case, spec_key
from builder.rebuild_tomtom_cases import ASCII, FILES, HISTORY, checked_eval, gold_row, read, sha, write
from common.paths import OPTION_A, RESULTS, SNAPSHOT

OLD_BOOKING_TRAPS = {"staff-overlap", "resource-overlap", "customer-overlap"}
CACHE = RESULTS / "four_code_rebuild_texts.jsonl"


def assign_traps(cases):
    """Affected case_id -> new trap, filling the least-used of the 4 codes per split and stratum."""
    assigned = {}
    for group in sorted({(c["split"], c["stratum"]) for c in cases if c["stratum"] in ("S3", "S4")}):
        members = [c for c in cases if (c["split"], c["stratum"]) == group]
        counts = Counter({t: 0 for t in VIOLATION_TARGETS})
        counts.update(c["target_trap"] for c in members if c["target_trap"] not in OLD_BOOKING_TRAPS)
        for c in sorted((c for c in members if c["target_trap"] in OLD_BOOKING_TRAPS), key=lambda c: c["case_id"]):
            trap = min(VIOLATION_TARGETS, key=lambda t: (counts[t], VIOLATION_TARGETS.index(t)))
            assigned[c["case_id"]] = trap
            counts[trap] += 1
    return assigned


def rebuild(world, old, trap, taken):
    _, stratum, idx = old["case_id"].split("_")
    for n in range(1, 51):
        side = random.Random(f"four-code-rebuild:{old['case_id']}:{n}")
        try:
            case = build_solvable_or_trap_case(world, side, old["split"], stratum, int(idx), trap=trap)
        except RuntimeError:
            continue
        if spec_key(case) not in taken:
            case.pop("gold")
            return case
    raise SystemExit(f"Could not build a unique {trap} case for {old['case_id']}")


def validate(case, ev):
    trap, stratum = case["target_trap"], case["stratum"]
    feasible = len(ev["feasible_set"])
    if stratum == "S3" and feasible == 0:
        return "S3 case has no feasible plan"
    if stratum == "S4" and feasible != 0:
        return "S4 case has a feasible plan"
    if not any(trap in labels for labels in ev["labels"].values()):
        return f"no plan has its trap {trap!r}"
    return None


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
    slots = {s["slot_id"]: s for s in world["slots"]}
    data = {name: read(OPTION_A / f"{name}.jsonl") for name in FILES}
    cases = data["dev_40"] + data["test_200"]
    traps = assign_traps(cases)
    taken = {spec_key(c) for c in cases if c["case_id"] not in traps}

    new_cases, new_gold, problems = {}, {}, []
    old_by_id = {c["case_id"]: c for c in cases}
    for cid, trap in traps.items():
        case = rebuild(world, old_by_id[cid], trap, taken)
        taken.add(spec_key(case))
        ev = checked_eval(case, slots)
        if (problem := validate(case, ev)):
            problems.append(f"{cid}: {problem}")
        new_cases[cid], new_gold[cid] = case, gold_row(case, ev)
        ci = case["canonical_intent"]
        print(f"{cid} {old_by_id[cid]['target_trap']} -> {trap} | services={ci['services']} date={ci['date']} "
              f"window={ci['time_window']['start_min']}-{ci['time_window']['end_min']} edges={ci['order_edges']} "
              f"budget={ci['budget_rm']} distance={ci['distance_km']} | plans={ev['total_plans']} "
              f"feasible={len(ev['feasible_set'])}")
    after = Counter((c["split"], c["stratum"], new_cases.get(c["case_id"], c)["target_trap"])
                    for c in cases if c["stratum"] in ("S3", "S4"))
    print(f"\n{len(new_cases)} cases rebuilt. Traps after rebuild: {dict(sorted(after.items()))}")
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
    for cid, case in new_cases.items():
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
            "auto_audit_flags": flags, "generator_model": cache[key]["model"],
            "rebuilt_for": "four-active-codes"}}
        print(f"{cid} | flags={flags} | {text}")

    stamp = hashlib.sha256(b"".join(sha(OPTION_A / f"{n}.jsonl").encode() for n in FILES)).hexdigest()[:12]
    folder = HISTORY / f"before-four-code-rebuild-{stamp}"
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
    forms = {r["case_id"]: r for r in data["a1_forms"]}
    for cid, case in new_cases.items():
        forms[cid] = {"case_id": cid, "split": case["split"], "intent": case["canonical_intent"]}
    data["a1_forms"] = [forms[c["case_id"]] for c in data["dev_40"] + data["test_200"] if c.get("a1_eligible")]
    for name in FILES:
        write(OPTION_A / f"{name}.jsonl", data[name], ASCII.get(name, True))

    manifest_path = OPTION_A / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    keys = {"dev_40": "dev", "test_200": "test", "a1_forms": "a1_forms", "gold_reference": "gold",
            "dev_40_prompted": "dev_prompted", "test_200_prompted": "test_prompted"}
    manifest["sha256"].update({keys[n]: sha(OPTION_A / f"{n}.jsonl") for n in FILES})
    manifest["test_s3_s4_primary_traps"] = dict(Counter(
        c["target_trap"] for c in data["test_200"] if c["stratum"] in ("S3", "S4")))
    manifest["violation_codes"] = list(VIOLATION_TARGETS)
    manifest["four_code_rebuild"] = {"rebuilt": {cid: new_cases[cid]["target_trap"] for cid in new_cases},
                                     "previous_files": f"history/{folder.name}", "regeneration_model": GEMINI_MODEL}
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Wrote {len(FILES)} files; previous copies in history/{folder.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

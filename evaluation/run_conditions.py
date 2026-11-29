"""Run chosen conditions on a case pack through run_evaluation (manifest, resume, scoring).

Examples (from the repo root):

    python -m evaluation.run_conditions --pack dev  --conditions A1,A2 --out results/<folder>
    python -m evaluation.run_conditions --pack test --conditions A4,A3I-0 --out results/<folder>
    python -m evaluation.run_conditions --pack test --conditions A4,A3I-0 --out results/<folder> --resume
    python -m evaluation.run_conditions --pack real --conditions A1,A2,A4,A3I-0 --out results/<folder>

The held-out packs (test, real) run only from a clean Git tree, and the commit is recorded in
run_provenance.json. A4 and A3I-0 share one attempt journal (model_attempts.jsonl). If Gemini
quota runs out (HTTP 429 after retries) the run stops without saving that case; resume it later
with the same command plus --resume. After inference, gemini_check.json lists every case whose
last Gemini attempt was not ok (A4 then ran grammar-only for it), and the command says so.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from common.paths import OPTION_A, REAL_USER, ROOT

# name -> (pack file, split, dataset recorded in run_manifest.json)
PACKS = {
    "dev": (OPTION_A / "pack" / "option-a-pack-v3" / "dev_40_pack.json", "dev", "option-a-pack-v3"),
    "test": (OPTION_A / "pack" / "option-a-pack-v3" / "test_200_pack.json", "held_out", "option-a-pack-v3"),
    "real": (REAL_USER / "pack" / "real-user-pack-v1" / "real_user_55_pack.json", "held_out", "real-user-pack-v1"),
}
CONDITIONS = ("A1", "A2", "A4", "A3I-0")


def _git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, check=True).stdout.strip()


def _build_adapters(names: list[str], journal_path: Path) -> list:
    from engine.pipeline import StatelessIARSEngine
    from evaluation.adapter import A1Adapter, A2Adapter, A3I0Adapter, A4Adapter, AttemptJournal

    engine = StatelessIARSEngine()
    journal = AttemptJournal(journal_path)
    make = {
        "A1": lambda: A1Adapter(engine),
        "A2": lambda: A2Adapter(engine),
        "A4": lambda: A4Adapter(engine, journal=journal),
        "A3I-0": lambda: A3I0Adapter(journal=journal),
    }
    return [make[n]() for n in names]


def _gemini_check(journal_path: Path) -> dict:
    """Last attempt status per (condition, case); lists every case not ending in ok."""
    last: dict[tuple[str, str], str] = {}
    counts: dict[str, int] = defaultdict(int)
    if journal_path.exists():
        for line in journal_path.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if row.get("phase") == "count_tokens" and row.get("status") != "context_cannot_fit":
                continue  # a token count is not a model answer; its failure shows in the prediction
            if row.get("status") == "transient_retry":
                continue
            key = (row["condition"], row["case_id"])
            last[key] = row["status"]
    not_ok = sorted(f"{c} {cid}: {s}" for (c, cid), s in last.items() if s != "ok")
    for (c, _), s in last.items():
        counts[f"{c} {s}"] += 1
    return {"cases_with_gemini_calls": len(last), "final_status_counts": dict(counts), "not_ok": not_ok}


def main() -> int:
    from dotenv import load_dotenv

    from evaluation.runner import GeminiQuotaExhausted, run_evaluation

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pack", choices=sorted(PACKS), required=True)
    ap.add_argument("--conditions", required=True, help=f"comma-separated, in run order, from {', '.join(CONDITIONS)}")
    ap.add_argument("--out", required=True, help="new results folder (or the stopped run's folder with --resume)")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--resamples", type=int, default=10_000)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    names = [n.strip() for n in args.conditions.split(",") if n.strip()]
    bad = [n for n in names if n not in CONDITIONS] + [n for n in set(names) if names.count(n) > 1]
    if bad or not names:
        ap.error(f"unknown or repeated condition(s): {bad or 'none given'}")
    cases_path, split, dataset = PACKS[args.pack]
    out = Path(args.out)

    commit, dirty = _git("rev-parse", "HEAD"), bool(_git("status", "--porcelain"))
    if split == "held_out" and dirty:
        print(f"Refusing the held-out {args.pack} pack: the Git tree has uncommitted changes.", file=sys.stderr)
        return 1

    holds_run = (out / "run_manifest.json").exists() or (out / "predictions.jsonl").exists()
    if holds_run and not args.resume:
        print(f"Refusing: {out} already holds a run; add --resume to continue it, or use a new folder.",
              file=sys.stderr)
        return 1
    if args.resume and not holds_run:
        print(f"Refusing --resume: {out} holds no run.", file=sys.stderr)
        return 1

    load_dotenv(ROOT / ".env")
    out.mkdir(parents=True, exist_ok=True)
    journal_path = out / "model_attempts.jsonl"
    adapters = _build_adapters(names, journal_path)
    with (out / "run_provenance.json").open("a", encoding="utf-8") as fh:  # one line per start or resume
        fh.write(json.dumps({"timestamp_utc": datetime.now(timezone.utc).isoformat(), "git_commit": commit,
                             "git_dirty": dirty, "pack": args.pack, "conditions": names,
                             "resume": args.resume}) + "\n")

    stopped = None
    try:
        run_evaluation(cases_path=cases_path, output_dir=out, adapters=adapters, dataset=dataset, split=split,
                       n_resamples=args.resamples, seed=args.seed, resume=args.resume)
    except GeminiQuotaExhausted as exc:
        stopped = exc

    check = _gemini_check(journal_path)
    (out / "gemini_check.json").write_text(json.dumps(check, indent=2), encoding="utf-8")
    if stopped is not None:
        print(f"STOPPED: Gemini quota exhausted ({stopped}). Saved cases are kept; nothing was scored.\n"
              f"Resume later with the same command plus --resume.", file=sys.stderr)
        return 2
    print(f"Done: {out}. Gemini calls: {check['cases_with_gemini_calls']} cases, {check['final_status_counts']}")
    if check["not_ok"]:
        print(f"WARNING: {len(check['not_ok'])} case(s) did not end with an ok Gemini reply "
              f"(see gemini_check.json): {check['not_ok']}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

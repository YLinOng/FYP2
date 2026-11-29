# FYP2: Multi-service booking benchmark and IARS evaluation

This repo builds a Kuala Lumpur multi-service booking benchmark. Its world (snapshot v3) uses 40 real Klang Valley shops in six categories: 24 from the main FYP's public catalogue and 16 researched for FYP2. Names, addresses, coordinates and some hours and prices are public facts; reviews, slot times and the remaining hours and prices are generated, and each field records its basis. Travel uses a stored traffic-free TomTom car matrix. The repo also runs four system conditions against it (A1, A2, A3I-0 and A4) and scores them on four violation codes: `customer-overlap`, `travel-buffer`, `budget` and `distance`.

## Layout

```
├── common/        shared paths (paths.py) and constants (constants.py: VIOLATION_CODES)
├── builder/       benchmark construction: world snapshot, cases, prompts, label fixes, TomTom matrix
├── engine/        deterministic scheduler (violation classifier + utility ranker)
├── evaluation/    condition adapters, frozen LLM-only (A3I-0) config, runner, scoring
├── tests/         unit tests
├── data/
│   ├── snapshot/      world_2025_07_15.json (vendors, packages, slots); sources/ (shop facts, geocoding);
│   │                  history/ (replaced snapshots and matrices with SHA256SUMS)
│   ├── option_a/      dev_40 / test_200 cases, prompted variants, A1 forms, gold reference, manifest,
│   │                  pack/ (evaluation packs; current: option-a-pack-v3), history/ (earlier files)
│   └── travel_matrix/ tomtom_matrix.json (written by builder.tomtom_matrix --fetch)
├── docs/          booking_rules.md (product business rules)
├── results/       evaluation run outputs (gitignored)
└── db/            PostgreSQL dump sme_booking.sql (gitignored, shared separately)
```

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows; use `source .venv/bin/activate` elsewhere
pip install -r requirements.txt
cp .env.example .env            # then fill in the values
```

| Variable | Used by |
| --- | --- |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_PORT` | `docker-compose.yml` |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | `builder.generate_prompts`, `evaluation.adapter` |
| `TOMTOM_API_KEY` | `builder.tomtom_matrix` |

### Database (optional)

```bash
docker compose up -d
psql -h 127.0.0.1 -p 5433 -U <user> -d sme_booking -f db/sme_booking.sql
```

## Running

Run every command from the repo root as a module (`python -m ...`) so that the `common`, `builder`, `engine` and `evaluation` packages resolve.

### Build the benchmark

The committed `data/` already holds the output of these steps. Run them again only if you are regenerating the data.

World snapshot v3 (29 Nov 2026). Each step has a dry run and never overwrites recorded files:

```bash
python -m builder.import_fyp_shops --fyp <FYP repo>   # main FYP's 24 C1-C6 shops -> data/snapshot/sources/fyp_shops_c1_c6.json
python -m builder.geocode_new_shops     # --fetch / --retry: TomTom Search points for the 16 new shops (needs TOMTOM_API_KEY)
python -m builder.build_world           # dry run; --install archives the old snapshot and matrix, writes v3
python -m builder.tomtom_matrix         # dry run; add --fetch to call TomTom routing (needs TOMTOM_API_KEY)
python -m builder.relabel_world_v3      # dry run; --write relabels cases, rebuilds broken traps (needs GEMINI_API_KEY)
python -m builder.build_case_pack       # dry run; --write -> data/option_a/pack/option-a-pack-v3/
```

The original v2 construction steps (`cases_construct`, `generate_prompts`, `fix_label_errors`) built the cases on the earlier fictional-vendor world. `cases_construct` and `fix_label_errors` now refuse to run, because they would overwrite later changes.

`builder/verify_cpsat.py` is a library. It provides the CP-SAT feasibility cross-check that `cases_construct` and `fix_label_errors` call.

### Evaluate

`evaluation.runner.run_evaluation(...)` runs the full inference and scoring pass. It writes `predictions.jsonl`, `run_manifest.json`, `case_scores.jsonl`, `summary.json` and `tables.md` to the output directory.

Each prediction is saved to `predictions.jsonl` as soon as its case finishes, so a stopped run keeps its (possibly paid) results. A folder that already holds a run is never overwritten. To continue a stopped run, call `run_evaluation(..., resume=True)` with the same output directory: saved predictions are kept, only missing cases run, and the resume is refused if the cases, travel matrix, conditions or config hashes differ from the saved `run_manifest.json`. Each resume is logged in `resume_log.jsonl`.

`evaluation.run_conditions` is the command-line way to do this for the option-a-pack-v3 packs:

```bash
python -m evaluation.run_conditions --pack dev  --conditions A1,A2,A4,A3I-0 --out results/<new folder>
python -m evaluation.run_conditions --pack test --conditions A1,A2 --out results/<new folder>
python -m evaluation.run_conditions --pack test --conditions A4,A3I-0 --out results/<folder> --resume
```

The held-out test pack runs only from a clean Git tree; each start or resume adds the commit to `run_provenance.json`. A4 and A3I-0 share `model_attempts.jsonl`. If Gemini quota runs out (HTTP 429 after retries), the run stops without saving that case (exit code 2); rerun the same command with `--resume` once quota is back. After the run, `gemini_check.json` lists every case whose last Gemini attempt was not ok, and a non-empty list gives exit code 3.

To rescore saved predictions without running inference again:

```bash
python -m evaluation.runner --cases <cases.json> --rescore-from results/<run>/predictions.jsonl --out results/<run>
```

`results/sample/` holds example scoring outputs.

### Tests

```bash
python -m unittest discover tests
```

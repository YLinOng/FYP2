# FYP2: Multi-service booking benchmark and IARS evaluation

This repo builds a synthetic Kuala Lumpur multi-service booking benchmark. It also runs four system conditions against it (A1, A2, A3I-0 and A4) and scores them on four violation codes: `customer-overlap`, `travel-buffer`, `budget` and `distance`.

## Layout

```
├── common/        shared paths (paths.py) and constants (constants.py: VIOLATION_CODES)
├── builder/       benchmark construction: world snapshot, cases, prompts, label fixes, TomTom matrix
├── engine/        deterministic scheduler (violation classifier + utility ranker)
├── evaluation/    condition adapters, frozen LLM-only (A3I-0) config, runner, scoring
├── tests/         unit tests
├── data/
│   ├── snapshot/      world_2025_07_15.json (vendors, packages, slots)
│   ├── option_a/      dev_40 / test_200 cases, prompted variants, A1 forms, gold reference, manifest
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

```bash
python -m builder.build_world          # -> data/snapshot/world_2025_07_15.json
python -m builder.cases_construct      # -> data/option_a/{dev_40,test_200,a1_forms,gold_reference}.jsonl + manifest.json
python -m builder.generate_prompts     # Gemini rewrites -> *_prompted.jsonl (needs GEMINI_API_KEY; BATCH_SIZE env optional)
python -m builder.fix_label_errors     # idempotent label corrections, refreshes manifest hashes
python -m builder.tomtom_matrix        # dry run; add --fetch to call TomTom (needs TOMTOM_API_KEY)
```

`builder/verify_cpsat.py` is a library. It provides the CP-SAT feasibility cross-check that `cases_construct` and `fix_label_errors` call.

### Evaluate

`evaluation.runner.run_evaluation(...)` runs the full inference and scoring pass. It writes `predictions.jsonl`, `run_manifest.json`, `case_scores.jsonl`, `summary.json` and `tables.md` to the output directory.

To rescore saved predictions without running inference again:

```bash
python -m evaluation.runner --cases <cases.json> --rescore-from results/<run>/predictions.jsonl --out results/<run>
```

`results/sample/` holds example scoring outputs.

### Tests

```bash
python -m unittest discover tests
```

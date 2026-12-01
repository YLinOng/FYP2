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
│   ├── snapshot/      world_2025_07_15.json (vendors, packages, slots, 16-18 July); world_2025_07_15_real14d.json
│   │                  (same world, 16-29 July); sources/ (shop facts, geocoding);
│   │                  history/ (replaced snapshots and matrices with SHA256SUMS)
│   ├── option_a/      dev_40 / test_200 cases, prompted variants, A1 forms, gold reference, manifest,
│   │                  pack/ (evaluation packs; current: option-a-pack-v3), history/ (earlier files)
│   ├── real_user/     real_user_55_benchmark.jsonl (human-written requests with annotated intent and status),
│   │                  pack/ (current: real-user-pack-v1)
│   └── travel_matrix/ tomtom_matrix.json (written by builder.tomtom_matrix --fetch)
├── docs/          booking_rules.md (product business rules)
├── server/        EasyBook demo API (FastAPI): accounts, bookings and IARS plan search on the 14-day world
├── frontend/      EasyBook demo UI (React + Ant Design, adapted from the main FYP's customer frontend)
└── results/       evaluation run outputs (gitignored)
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
| `GEMINI_API_KEY`, `GEMINI_MODEL` | `builder.generate_prompts`, `evaluation.adapter` |
| `TOMTOM_API_KEY` | `builder.tomtom_matrix` |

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

The real-user pack is built from `data/real_user/real_user_55_benchmark.jsonl` on the 14-day world, whose 16-18 July slots are identical to `world_2025_07_15.json`:

```bash
python -m builder.build_real_user_pack  # dry run; --write -> data/real_user/pack/real-user-pack-v1/
```

It follows the option-a-pack-v3 rules. Solvable cases get candidate pools from `cases_construct.bind_pools`, capped at 12 slots per service for every case, with CP-SAT-checked labels. Under this cap, real_10 and real_30 have no feasible plan, so their correct answer is "no plan fits". Review and unsupported cases get no candidate slots and are not A1-eligible. Bare-date clocks become 09:00 Malaysia time. real_05's clock is 16 July, so its "today" falls inside the world.

The original v2 construction steps (`cases_construct`, `generate_prompts`, `fix_label_errors`) built the cases on the earlier fictional-vendor world. `cases_construct` and `fix_label_errors` now refuse to run, because they would overwrite later changes.

`builder/verify_cpsat.py` is a library. It provides the CP-SAT feasibility cross-check that `cases_construct` and `fix_label_errors` call.

### Evaluate

`evaluation.runner.run_evaluation(...)` runs the full inference and scoring pass. It writes `predictions.jsonl`, `run_manifest.json`, `case_scores.jsonl`, `summary.json` and `tables.md` to the output directory.

Each prediction is saved to `predictions.jsonl` as soon as its case finishes, so a stopped run keeps its (possibly paid) results. A folder that already holds a run is never overwritten. To continue a stopped run, call `run_evaluation(..., resume=True)` with the same output directory: saved predictions are kept, only missing cases run, and the resume is refused if the cases, travel matrix, conditions or config hashes differ from the saved `run_manifest.json`. Each resume is logged in `resume_log.jsonl`.

`evaluation.run_conditions` is the command-line way to do this for the option-a-pack-v3 packs (`dev`, `test`) and the real-user pack (`real`):

```bash
python -m evaluation.run_conditions --pack dev  --conditions A1,A2,A4,A3I-0 --out results/<new folder>
python -m evaluation.run_conditions --pack test --conditions A1,A2 --out results/<new folder>
python -m evaluation.run_conditions --pack test --conditions A4,A3I-0 --out results/<folder> --resume
python -m evaluation.run_conditions --pack real --conditions A1,A2,A4,A3I-0 --out results/<new folder>
```

The held-out packs (`test`, `real`) run only from a clean Git tree; each start or resume adds the commit to `run_provenance.json`. A4 and A3I-0 share `model_attempts.jsonl`. If Gemini quota runs out (HTTP 429 after retries), the run stops without saving that case (exit code 2); rerun the same command with `--resume` once quota is back. After the run, `gemini_check.json` lists every case whose last Gemini attempt was not ok, and a non-empty list gives exit code 3.

To rescore saved predictions without running inference again:

```bash
python -m evaluation.runner --cases <cases.json> --rescore-from results/<run>/predictions.jsonl --out results/<run>
```

`results/sample/` holds example scoring outputs.

### EasyBook demo app

A customer-facing demo of the IARS engine, using the main FYP's EasyBook look. It runs on `world_2025_07_15_real14d.json` at the benchmark clock (Tuesday 15 July 2025, 09:00 Malaysia time), so times can be booked from 16 to 29 July. Two terminals, both from the repo root:

```bash
python -m uvicorn server.app:create_app --factory --port 8000    # API
cd frontend && npm install && npm run dev                       # UI at http://127.0.0.1:5173 (proxies /api to :8000)
```

- **Accounts:** register and log in. Accounts, sessions and bookings are kept in `server/.data/easybook.sqlite3` (gitignored; set `EASYBOOK_DB` to use another file). Delete the file to start over.
- **Plan my day:** a typed request runs through `StatelessIARSEngine` unchanged: A2 (grammar only) by default, or A4 when the Gemini fallback switch is on and `GEMINI_API_KEY` is set. Replies and the requirements form update the saved intent and search again. Only candidate binding differs from the benchmark (`server/planner.py`): slots come from the whole world for the requested date, then each service keeps at most 12 free slots, spread evenly as in the real-user pack.
- **No clashing bookings:** one customer's confirmed bookings never overlap and always leave at least the TomTom drive time between shops (`server/conflicts.py`). The plan search leaves out clashing times, shop timetables mark them, and the booking endpoint checks again inside one SQLite transaction. A shop's staff member or resource can't be booked twice.
- **Browse:** category and shop pages show each shop's packages and day timetable, and a single time can be booked there under the same rules.

### Tests

```bash
python -m unittest discover tests
```

# How the benchmark data was created and preprocessed

This document explains where every dataset in [`data/`](../data/) comes from and what was done to it
before evaluation. It covers four pieces of data:

| Data | File(s) | Built by | Size |
| --- | --- | --- | --- |
| World snapshot (shops, packages, slots) | [`data/snapshot/world_2025_07_15.json`](../data/snapshot/world_2025_07_15.json), [`world_2025_07_15_real14d.json`](../data/snapshot/world_2025_07_15_real14d.json) | `builder.build_world` | 40 shops, 120 packages; 1,212 slots (16-18 July) or 5,656 slots (16-29 July) |
| Travel matrix | [`data/travel_matrix/tomtom_matrix.json`](../data/travel_matrix/tomtom_matrix.json) | `builder.tomtom_matrix` | 1,560 shop-to-shop pairs |
| Synthetic requests (Option A) | [`data/option_a/`](../data/option_a/) | `builder.cases_construct`, `builder.generate_prompts` and later fix scripts | dev 40, test 200 |
| Real-user requests | [`data/real_user/real_user_55_benchmark.jsonl`](../data/real_user/real_user_55_benchmark.jsonl) | Google Form, cleaned and annotated by hand | 55 |

The synthetic and real-user requests are both turned into **evaluation packs** (one JSON file per
split) that the runner reads. A pack joins each request with its candidate slots, opening hours and
reference labels. Section 5 describes the packs, section 6 how labels are computed for both, and section 7 how
the systems' answers are scored against them.

The reference clock for every case is **Tuesday 15 July 2025, 09:00 Malaysia time (UTC+8)**, except
one real-user case (real_05, see 4.4).

---

## 1. World snapshot v3: shops, packages and slots

The world is the set of shops a system can book. Version 3 (`booking-benchmark-v3`, built 29 Nov 2026)
uses 40 real Klang Valley shops in the six research categories:

| Category | Hair | Nail | Facial | Badminton | Gym | Swimming |
| --- | --- | --- | --- | --- | --- | --- |
| Shops | 7 | 7 | 7 | 7 | 6 | 6 |

### 1.1 Shop sources

1. **24 shops from the main FYP** (`builder.import_fyp_shops`). Copied read-only from the main FYP's
   public catalogue files (`klang-valley-public-catalogue-v1.json`, `-v2.json` and the approved name
   corrections). Only categories C1-C6 are kept; karaoke (C7), pickleball (C10) and the main FYP's
   fictional Meranti Sports Hub are left out. Opening hours are kept only where the main FYP marks
   them verified or published, and package prices only where their price basis is published (or
   derived from a published rate). Output: [`sources/fyp_shops_c1_c6.json`](../data/snapshot/sources/fyp_shops_c1_c6.json).
2. **16 shops researched for FYP2**, recorded in [`sources/new_shops_v3.json`](../data/snapshot/sources/new_shops_v3.json)
   with their source pages.
3. **Geocoding of the 16 new shops** (`builder.geocode_new_shops`). A shop whose source page gives GPS
   coordinates keeps them. The others are looked up with TomTom Fuzzy Search (country MY, one result).
   The result type, score, matched address and POI name are stored so each point can be reviewed, and a
   result outside the Klang Valley bounding box stops the run. Points that needed a second lookup were
   reviewed and recorded in [`new_shops_v3_geocode_retries.json`](../data/snapshot/sources/new_shops_v3_geocode_retries.json),
   which replaces the first lookup.

### 1.2 What is public and what is generated

Every field records its basis, so real facts and generated values are never mixed silently.

| Field | Basis |
| --- | --- |
| Name, address, town, source URLs | Public |
| Coordinates | Main FYP's recorded point (official pin or approximate anchor) or TomTom/published GPS for new shops, with an uncertainty in metres |
| Opening hours | Public for 23 shops; generated for 17 (wellness 09:00-21:00, sports 07:00-22:00; two gyms and two badminton halls run late to 02:00) |
| Packages and prices | 3 packages per shop. Published packages are used first (19 of 120); the rest are generated Budget / Standard / Premium tiers with a fixed duration and a base price scaled by a per-shop factor of 0.90-1.15 |
| Review score | Generated, 3.60-4.90 |
| Slot times, staff and resource IDs | Generated |
| Distance from KL centre | Straight-line (haversine) km from 3.1390 N, 101.6869 E |

Public facts were read in October-November 2026 and are not verified for July 2025; the snapshot says so
in its `field_basis`.

All generated values come from a SHA-256 hash of a fixed string (for example `review:<shop key>`) rather
than a random number generator, so rebuilding the world always gives the same values.

### 1.3 Slots

For each shop and day, up to 10 start times are spread over the opening hours on a 30-minute grid. Odd
and even shops are staggered by 30 minutes, and late-opening shops get extra starts at 21:30, 22:30 and
23:30. Each start is given one of the shop's packages in rotation (or the longest package that still
finishes before closing), which sets the slot's end time and price.

Two snapshots are built from the same rules:

- `world_2025_07_15.json`: Wed 16 to Fri 18 July 2025, used by the synthetic cases.
- `world_2025_07_15_real14d.json`: 16 to 29 July 2025, used by the real-user cases (people asked for
  weekends and next week) and the EasyBook demo. It applies the weekday-specific hours that four shops
  publish. Its 16-18 July slots are identical to the 3-day snapshot.

The SHA-256 of every source file is stored inside the snapshot. The replaced v2 snapshot (fictional
vendors) is archived in [`data/snapshot/history/`](../data/snapshot/history/).

## 2. Travel matrix

`builder.tomtom_matrix` calls TomTom Routing v1 once for every ordered pair of the 40 shops
(40 × 39 = 1,560 pairs) with `traffic=false` and stores `noTrafficTravelTimeInSeconds` and the road
distance. This mirrors the main FYP product's traffic-free policy. The profile is recorded as
`tomtom-v1-car-no-traffic-v1`. Results are written after every pair so an interrupted run resumes.

## 3. Synthetic requests (Option A: dev 40, test 200)

![Synthetic data pipeline](figures/fig3_1_synthetic_pipeline.png)

*Figure 3.1: Synthetic data pipeline.*

### 3.1 Structured specifications

`builder.cases_construct` first builds each case as a structured specification (the "canonical intent"),
then a request text is written for it (3.2). Cases are split into six strata:

| Stratum | What it tests | Expected status | dev | test |
| --- | --- | --- | --- | --- |
| S1 | Clear, explicit request | completed | 7 | 35 |
| S2 | Paraphrased services and informal order | completed | 9 | 45 |
| S3 | Solvable, but with a trap: a plan that breaks one rule | completed | 10 | 50 |
| S4 | No plan satisfies the request (trap makes it infeasible) | completed (correct answer: no plan fits) | 6 | 30 |
| S5 | Ambiguous or incomplete request | needs_review / clarification | 5 | 25 |
| S6 | Scope and boundary edges | clarification, or completed for the midnight window | 3 | 15 |

For S1-S4, the builder:

1. Picks 2 services (3 for every third S1-S3 case) from the six categories, a date (16, 17 or 18 July
   in turn) and a time window: morning 08:30-12:00, afternoon 12:00-17:00, evening 17:00-21:00,
   13:30-17:00 or 13:00-19:00.
2. Binds a **candidate pool** per service (`bind_pools`): all slots of that category on that date inside
   the window, sorted by time, then thinned to `cap_k` evenly spaced slots. Small cases use 4 slots,
   scaled cases 8, 10 or 12.
3. Adds an order edge for travel-buffer traps and for half of S1/S2, and sets `any_vendor_preference`
   for every fourth case.
4. Sets the trap. In S3 the request stays solvable, but the naive earliest-slot plan (what A1 picks)
   breaks the target rule: the budget is set between the cheapest feasible plan and A1's plan, the
   distance limit between the closest feasible plan and A1's plan, and so on. In S4 the budget, distance
   or window is tightened until no plan is feasible.
5. Keeps the case only if S1-S3 have at least one feasible plan and S4 has none, and if the CP-SAT
   cross-check (section 6) agrees exactly with the brute-force enumeration.

S5 cases inject one edge condition: an event-relative time ("after lunch"), a bare clock ("at 3"),
a past date (10 July), a contradictory order, or a missing date. S6 cases request an out-of-scope
service (karaoke), four services (over the 3-service cap), a typo in the first service name, or a
window that crosses midnight (to 01:30). S5 and S6 cases have no candidate slots, except the
midnight cases, which are solvable.

A1-eligible cases (those a structured form can express) get a form entry in
[`a1_forms.jsonl`](../data/option_a/a1_forms.jsonl) (193 rows), and every case gets a row in
[`gold_reference.jsonl`](../data/option_a/gold_reference.jsonl) (240 rows).

### 3.2 Request text generation

`builder.generate_prompts` sends each specification to Gemini (recorded generator: `gemini-3.1-flash-lite`,
temperature 0.7, JSON output) with a fixed system prompt that requires the message to:

- express every non-null constraint, and never invent a date, time, budget, distance, shop or order;
- resolve relative dates ("tomorrow", "this Thursday") against Tuesday 15 July 2025;
- use daypart words ("morning", "evening") only when the window matches the Malaysian dayparts exactly,
  and otherwise give clock times;
- imply no sequence when the case has no order edges;
- follow the case's style (terse mobile, polite full, Malaysian casual or multi-clause messy) and the
  stratum's directive (for S5, keep the ambiguity unresolved).

Each generated text is then checked automatically (`audit_text`) for a missing or invented budget, a
missing or invented distance, unintended vague time words and similar faults. The result is stored in
`dev_40_prompted.jsonl` and `test_200_prompted.jsonl` as `raw_request_text` with `generator_notes`.

### 3.3 Corrections after generation

The cases were corrected several times after review. Each correction is a script in [`builder/`](../builder/)
that copies every file it changes into [`data/option_a/history/`](../data/option_a/history/) with a
`SHA256SUMS` file first, and records itself in [`manifest.json`](../data/option_a/manifest.json):

| Correction | Script | What changed |
| --- | --- | --- |
| Label errors | `fix_label_errors` | Order edges and service lists that disagreed with the text were corrected; one text was edited where the faithful label made a solvable case infeasible |
| Midnight window | `fix_midnight_cases` | The 5 midnight cases had no candidate slots; each got the latest start (21:00 down to 18:00) that gives a feasible plan, and 4 texts were regenerated |
| TomTom travel | `relabel_tomtom`, `rebuild_tomtom_cases` | Labels recomputed with TomTom times; 4 test cases that became unsolvable were rebuilt, and dev_S6_002 became an ordinary solvable case after its typo was removed |
| Four violation codes | `rebuild_four_code_traps` | On 29 Nov 2026 staff-overlap and resource-overlap were dropped and existing bookings are no longer read. The 50 S3/S4 cases whose trap depended on them were given a new trap from the four codes and a new text |
| Any-vendor label | `fix_any_vendor_labels` | dev_S3_003 and test_S3_027 say any vendor is fine; `any_vendor_preference` set to true (labels unaffected) |
| World v3 | `relabel_world_v3` | Moving to the real-shop world: 146 cases relabelled with their own intent and pool size, 52 cases whose trap no longer worked were rebuilt with a new spec and text |

The case files still contain an `existing_bookings` field from the original construction. It is ignored
by the labels and by every condition.

## 4. Real-user requests (55)

![Real-user data pipeline](figures/fig3_2_real_user_pipeline.png)

*Figure 3.2: Real-user data pipeline.*

### 4.1 Collection

Real requests were collected through a Google Form. Each of the 28 responses gave two requests for a
multi-service booking: a **short** one and a **long** one. This gives 28 × 2 = 56 raw request strings.
Respondents wrote freely, so the text contains typos, Malaysian English (Manglish), vague times, single
services, multi-day plans and other content the synthetic cases do not cover. The raw form export and the
cleaning itself are kept outside this repository; only the cleaned, annotated file is committed.

### 4.2 Cleaning

1. **Flatten and trim.** The 28 rows × 2 columns were unpacked into 56 individual strings. Leading and
   trailing spaces and leading newlines were removed (4 entries were affected: Row 1 long, Row 9 long,
   Row 10 short and Row 20 short). Internal phrasing, typos, casing and Manglish were left as written.
2. **Exact deduplication (56 → 55).** Row 13's long request was identical to Row 12's long request
   ("hey can help book badminton and also nails? want to do nails first then only play badminton haha.
   this friday evening"), so the Row 13 copy was removed. 55 unique requests remain; there is no R13_L.
3. **Safety redaction.** Row 2's long request (R02_L) contained a self-harm sentence beginning "My friend
   all simply rejected the plans...". The text was truncated before that sentence, keeping only the
   booking request ("Help me to book a gym facility and swimming for Sunday..."). The case's
   `annotation_notes` records the redaction.
4. **Noise kept on purpose.** Typos ("tomrrow", "swiming", "q week from now", "satruday", "strting"),
   punctuation and spacing quirks and informal phrasing were **not** corrected. Testing how the parser
   (A2) and the parser with model fallback (A4) cope with raw user text is the purpose of this set.

### 4.3 Structuring

Each request became one JSON line in [`real_user_55_benchmark.jsonl`](../data/real_user/real_user_55_benchmark.jsonl):

| Field | Meaning |
| --- | --- |
| `case_id` | `real_NN_RXX_S` or `real_NN_RXX_L`: running number 01-55, form row 00-27, short or long (real_01_R00_S to real_55_R27_L) |
| `source_id` | Form row and length, for example `R02_L` |
| `prompt_length` | `short` (28) or `long` (27) |
| `user_message` | The cleaned request text |
| `scenario_clock_iso` | `2025-07-15` for every case except real_05 (`2025-07-16`) |
| `world_id` | `world_2025_07_15_real14d` (the 14-day world) |
| `expected_status` | `solvable`, `review_or_clarification` or `unsupported_input` (4.4) |
| `reference_intent` | Services, date, time `{start, end}`, order, budget (RM) and distance (km) as a human reads the request |
| `phenomenon` | A short tag for what makes the request interesting, for example `clean_explicit`, `vague_time`, `qwerty_typo_offset` |
| `annotation_notes` | Why the status and intent were chosen |

### 4.4 Annotation rules

**Intent.** Services are mapped to the six categories (manicure and pedicure both map to `nail`; "saloon"
to `hair`). Relative dates are resolved against Tuesday 15 July 2025: "Sunday" is 20 July, "next week
Friday" is 25 July, "2 days from now" is 17 July. Only explicit clock times are written into `time`
("2pm" → 14:00); a missing start or end is left null. An order is recorded only when the text states one.

**Status** (schema-fit triage). The status says what a correct system should do with the request:

| Status | Count | When |
| --- | --- | --- |
| `solvable` | 30 | 2-3 in-scope services, a concrete date inside the world's 16-29 July days, and any time given as clock times. Typos, Manglish and distractor context are allowed |
| `review_or_clarification` | 19 | The request fits the schema but is incomplete or vague: a single service (8), a missing or underspecified date ("this weekend", "weekday evening"), a vague time ("Sunday morning", "sat afternoon"), an undecided or unnamed service ("hairstyling or nail saloon", "beauty stuff"), or a time that applies to one service only |
| `unsupported_input` | 6 | The request cannot be expressed as one booking on one day: per-service fixed times (2), multi-day itineraries (2), a recurring weekly schedule (1), or a date outside the 14-day horizon (5 December 2025) |

**real_05** ("book the nearest saloon store and badminton court for today") is the only case whose clock
is moved, to Wednesday 16 July 2025. With the default clock "today" would be 15 July, which has no slots.
Slots before the 09:00 clock are not candidates.

Of the 30 solvable cases, 25 ask for two services and 5 for three; 18 give a time, 7 a budget, 5 a
distance and 5 an order.

## 5. Evaluation packs

Both pack builders do a dry run by default, validate everything in memory, and write only with `--write`
into a new version folder. An existing pack is never overwritten, and each folder has a `SHA256SUMS`.

Each pack case contains:

- **inputs** given to a system: `case_id`, `request_text`, `scenario_clock_iso`, `candidate_slots`,
  `vendor_opening_hours`, `shop_catalogue`. A candidate slot shows only its ID, service, shop, package,
  start, end, price, review score and distance from KL; staff, resources, coordinates and labels are
  hidden. The TomTom matrix is attached by the runner at run time.
- **reference**, opened only for scoring: `canonical_intent`, `plan_violations` (every possible plan and
  its violation codes), `feasible_utilities`, `plan_tie_breakers` and `ref_best_plan_id`.
- **flags**: `form_representable` (A1-eligible) and `is_ambiguous` (a review or clarification answer is
  expected).

### 5.1 option-a-pack-v3 (synthetic)

`builder.build_case_pack` joins each case's specification, generated text, slot details from the 3-day
world and labels. Labels are recomputed (section 6) and must agree with `gold_reference.jsonl`, or nothing
is written.

### 5.2 real-user-pack-v1

`builder.build_real_user_pack` reads `real_user_55_benchmark.jsonl` and the 14-day world and follows the
same rules as option-a-pack-v3, so results can be compared with test_200:

1. **Validation.** Every row must have all fields, a known status and the 14-day world. Services must be
   distinct in-scope categories, times valid HH:MM with the end after the start, and a solvable case must
   have 1-3 services and a date that has slots and is not before the clock.
2. **Status mapping.** `solvable` → `completed`, `review_or_clarification` → `needs_review`,
   `unsupported_input` → `clarification`.
3. **Clock.** A bare date becomes 09:00 Malaysia time (`2025-07-15T09:00:00+08:00`).
4. **Intent.** Service names become categories, the order list becomes order edges between consecutive
   services, and time stays `{start, end}` in HH:MM, so a start-only request is not given an invented end.
5. **Candidate pools (solvable cases only).** `bind_pools` with the case's date and window: a missing start
   means from opening (or from the clock time on the clock's own day), a missing end means to closing,
   including after midnight. Every pool is capped at **12 slots per service** (the largest synthetic tier
   and the product's candidate limit), applied the same way to every case without looking at the labels.
   Opening hours are those of the case's date, including published weekday hours.
6. **Labels.** Computed as in section 6 and cross-checked with CP-SAT.
7. **Review and unsupported cases** get no candidate slots and an empty reference, and are not A1-eligible,
   like S5/S6 in test_200. Their annotated status, phenomenon and notes stay in the pack for analysis;
   the runner never passes them to a system.

Result: 55 cases, 30 completed, 19 needs_review, 6 clarification, 12,121 labelled plans. Under the
12-slot cap, **real_10 and real_30 have no feasible plan**, so their correct answer is "no plan fits",
like test_200's S4 cases (decided 30 Nov 2026).

## 6. How reference labels are computed

[`builder/verify_cpsat.py`](../builder/verify_cpsat.py) labels every plan (one slot from each service's
pool) with four violation codes:

| Code | A plan breaks it when |
| --- | --- |
| `customer-overlap` | Two of its services overlap in time (one customer cannot attend both) |
| `travel-buffer` | The gap between consecutive services (in the requested order, otherwise by start time) is shorter than the TomTom drive time between the two shops, rounded up to whole minutes |
| `budget` | The total price exceeds the budget (compared in sen; equal is allowed) |
| `distance` | Any shop is farther from the KL centre than the distance limit |

A plan with no violation is feasible. Feasible plans are ranked by utility:

`utility = 0.6 × (mean review − 1) / 4 + 0.4 × max(0, 1 − road km between consecutive shops / 20)`

Ties go to the lower total price, then the earlier first start, then the sorted slot IDs (the same rule as
the engine and the scorer). The best plan is the reference answer.

Every label set is computed twice: by enumerating every plan, and by a CP-SAT model (OR-Tools). The two
feasible sets must match exactly, or the build stops. The label code reads the TomTom matrix directly,
never through `engine/`, so the reference stays independent of the system being tested.

## 7. How the data is scored

Each system condition (A1, A2, A4 and A3I-0) is run on a pack, and its answer to every case is compared
with the reference from section 6. Every answer ends in exactly one outcome: `correct`,
`incorrect_feasible`, `incorrect_clashing`, `needs_review_or_clarification`, `unsupported_input` or
`technical_failure`. A clear case is `correct` only when the intent matches, every plan carries the exact
violation codes and the reference-best plan is chosen. Completing an ambiguous case (one whose expected
status is review or clarification) is always wrong.

The outcomes are turned into metrics, reported for groups of cases such as all cases, A1-eligible cases
and cases with a feasible plan:

- **End-to-end:** E2E solve rate, Top-1 best match, Top-1 feasibility and mean utility regret.
- **When to answer:** selective accuracy, automation coverage, false abstention rate and safe
  abstention rate.
- **Understanding the request:** intent exact match and intent field F1.
- **Checking the plans:** feasible F1 and violation macro-F1 over the four codes.

Conditions are compared pairwise with a paired bootstrap and McNemar's test.

The full definitions, including each metric's denominator and how intents are normalised before they are
compared, are in the Outcomes section of [iars-conditions.md](iars-conditions.md#outcomes).

## 8. Rebuilding the data

The committed `data/` already holds every output. To regenerate (each step has a dry run and never
overwrites recorded files):

```bash
python -m builder.import_fyp_shops --fyp <FYP repo>
python -m builder.geocode_new_shops --fetch          # needs TOMTOM_API_KEY
python -m builder.build_world --install
python -m builder.tomtom_matrix --fetch              # needs TOMTOM_API_KEY
python -m builder.relabel_world_v3 --write           # needs GEMINI_API_KEY
python -m builder.build_case_pack --write
python -m builder.build_real_user_pack --write
```

`cases_construct` and `fix_label_errors` built the original v2 cases on the fictional-vendor world. They
now refuse to run, because they would overwrite the later corrections in section 3.3.

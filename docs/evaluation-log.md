# FYP2 evaluation log

Events that can affect FYP2 evaluation results: configuration changes, dry runs, model switches
and any look at held-out (test) material. Add new entries at the bottom and never rewrite old
ones; correct a mistake with a later entry. Times are Malaysia time (UTC+8) unless marked UTC.

Run folders under `results/` are gitignored, so each entry records the SHA-256 of the files it
relies on.

Earlier FYP2 work (world v3, TomTom gold labels, A2/A3I/A4 dry runs before 29 Nov 2026 evening)
is described in the commit history and `docs/iars-conditions.md`; it was not logged here.

---

## 2026-11-29: A4 dev dry run 2 (gemini-3.1-flash-lite), after commit 8f7af27

- Purpose: check commit 8f7af27 (tighter fallback merge) on the 40 dev cases. Development only.
- Folder `results/dev-dryrun-a4-dev40-run2-2026-11-29` (about 19:54–19:59).
- Engine `f19ac7e7187f3acbcb06a83d16c678ea4cfcd3a04d160111133931e6e5333e26`,
  A4 `9c620e23bd9f85c490c9d59e5f913074cd6595282a903639322f81fdae23150a`,
  fallback `f7cc1c0faadbf0066c9e0aa64c832b7d719ea4a7928007b8135a9bf2d5cc37a4`.
- `predictions.jsonl` SHA-256 `20cf4937818e160f215af0f5084e003482b31cf316a7dc7b80a7a6d339188614`.
- Result: 32 correct, 2 incorrect_feasible, 2 incorrect_clashing, 4 review/clarification.
  12 HTTP 504 transport retries, all recovered. The earlier A2/A4 run
  (`dev-dryrun-a2-a4-dev40-2026-11-29`), rescored with the current scorer, also has A4 at 32.
- Problems found:
  - dev_S2_004, dev_S6_003: Gemini proposed an `order` from a plain list of services
    ("a swimming session and a mani-pedi"); the merge accepted it because `order` was empty,
    not locked, and the result was a lower-ranked plan.
  - dev_S5_001 ("at 3"), dev_S5_005 ("sometime after lunch"): Gemini settled the vague time in
    the canonical shape (`{"start": "15:00"}`, `{"start": "13:00"}`), which passed the shape
    check; both ambiguous cases completed with a clashing plan.

## 2026-11-29: Gemini quota checks

- One 5-token test request to `gemini-3.1-flash-lite`: `503 UNAVAILABLE` (high demand, not a
  quota error). A second test request succeeded (6 tokens).
- The 429s seen today were all the free tier's per-minute limit
  (`GenerateRequestsPerMinutePerProjectPerModel-FreeTier`, 15 requests per minute); no daily
  limit was reported.

## 2026-11-29: held-out gold labels seen during A4 design

While assessing the vague-time hard block below, the gold `time_window` and `is_ambiguous`
values of 9 held-out test cases were read: test_S2_024, test_S2_027, test_S5_005, test_S5_009,
test_S5_010, test_S5_015, test_S5_020, test_S5_021, test_S5_025. The request texts of
test_S2_024 and test_S2_027 were also read. Finding: test_S2_024 and test_S2_027 are clear
cases (gold window afternoon 12:00–17:00) that the hard block now stops; the 7 S5 cases are
ambiguous. No change was made because of this look; the block was kept as the user specified it.
These 9 cases' held-out status should be judged with this entry in mind.

## 2026-11-29: A4 fixes, model switch and pacer (commit b815336)

Changes, all specified by the user:

1. `engine/pipeline.py`: an `order` proposal is ignored unless its `source_quote` matches
   `_ORDER_CUE_RE` (before, after, then, first, followed, …).
2. `engine/parser.py`: "around X" also records `approximate_time`; vague time words (when no
   time is locked) also record `vague_time`. Both are unsupported conditions, so the request
   stops for review and A4 never calls Gemini for it.
3. `evaluation/adapter.py`: the A4 prompt forbids `order` from a plain "and"/"also" list.
4. `evaluation/adapter.py`: A4 fallback model `gemini-3.1-flash-lite` → `gemini-3.5-flash-lite`
   (config ID unchanged, `a4-meaning-fallback-v1`). A3I-0 stays on 3.1 flash-lite.
5. `evaluation/adapter.py`: `_pace_genai_call`, a process-wide pacer keeping A4 and A3I-0
   generate calls at least 4.2 s apart. It is not part of any config hash.
6. `tests/test_pipeline_checks.py`: three tests that let the fallback settle dev_S5_001's vague
   time were replaced; new tests cover the hard blocks, time shapes and the order-cue rule.

The A4 result below reflects changes 1–4 together; the model switch cannot be separated from
the rule changes.

Hashes at b815336: engine `5ccaad54aa7c8af6674b925cfec6663d40a7acab7c3d7ba68fd785a4d749b466`,
A2 `5dcd7b943750de88b12c150491495fa4979d48deabb29cfc5857b92f997377e2`,
A4 `d2bfa413ed542ab490732d412a5d03e704faa55beaf3d09e689815ba90da772d`,
A4 fallback `a8a0b1fd08a2b71d83add2a6f7fa6fded608dac8e791ee1fa006a7619a9c826b`.

Effect on A2 (offline, all 240 dev and test cases, committed code before vs after): status,
intent, plan labels and selection unchanged; `status_reason` gains `;unsupported:vague_time`
on 11 cases (dev_S5_001, dev_S5_005, test_S2_024, test_S2_027 and 7 test S5 cases). Those 11
cases no longer call A4's fallback.

Known side effects, accepted for now:
- test_S2_024 and test_S2_027 ("tomorrow afternoon between 12 and 5") are clear but now stop for
  review, because the grammar cannot read the range and "afternoon" triggers `vague_time`.
- The vague-word check reads the whole request: dev_S5_001 is blocked by its greeting "Good
  morning". The same request without a greeting has no tentative time, so Gemini could still
  propose a time for it.

## 2026-11-29: A4 dev dry run 3 (3.5 flash-lite, unpaced)

- Folder `results/dev-dryrun-a4-dev40-run3-35fl-2026-11-29`, code as b815336 without the pacer.
- `predictions.jsonl` SHA-256 `6f6456e19993286991e40e5a3b7e790a85099826a1fe09af72fa6830753d9ffd`.
- Not a valid A4 run: dev_S3_006 and dev_S3_007 hit the per-minute limit (429) four times each
  and ran grammar-only. Scored 34 correct, 0 wrong, 6 review/clarification.

## 2026-11-29: A4 dev dry run 4 (3.5 flash-lite, paced): the current A4 dev result

- Folder `results/dev-dryrun-a4-dev40-run4-35fl-paced-2026-11-29`, code as b815336.
- `predictions.jsonl` SHA-256 `6f6456e19993286991e40e5a3b7e790a85099826a1fe09af72fa6830753d9ffd`
  (identical to run 3), `model_attempts.jsonl`
  `28fafcad724fa5b821c354725d620dd47106534c7edaede4f3a3b753fde84b27`.
- 28 cases called Gemini; all 28 first attempts `ok`, no retries.
- Result: 34 correct, 0 incorrect, 6 review/clarification (E2E 85.0%). A4's outcome equals A2's
  on every dev case.

## 2026-11-29: A3I model switch to gemini-3.5-flash-lite and A3I dev dry run

- Decision (user, option 1 of three offered): A3I-0 moves to `gemini-3.5-flash-lite`, matching
  A4. The config ID is renamed `a3i-1-tomtom-4code` → `a3i-1-tomtom-4code-35fl` so the change
  shows in results. No other setting, prompt or schema change. This corrects the earlier entry's
  "A3I-0 stays on 3.1 flash-lite", which was true at commit b815336.
- New A3I config hash `c0be4eab817d405d04f5c67e4fbcbc1391747437b8f6a532c758f53ddc291c73`.
- One test request with thinking level `MEDIUM` succeeded (63 thinking tokens) before the run.
- Folder `results/dev-dryrun-a3i1-35fl-dev40-2026-11-29` (13:45–13:54 UTC), paced.
  `predictions.jsonl` SHA-256 `34b6cadc9d0df4a1b98bb5a12c2330ef92f1870221bd3468b8f818c9b7f5866c`,
  `model_attempts.jsonl` `33745853ea6e7ea1e68b3d3b6b6cadcdda543a4b5d398cb1ef400136d66fad21`.
- 41 generate calls (one validation retry: dev_S3_001 omitted 26 plan indices), no transport
  errors, all finish reasons STOP; 517,266 tokens in total, 216,326 thinking, largest output
  12,095 tokens (limit 65,536).
- Result: 16 correct, 18 incorrect_feasible (17 mislabelled decoy plan, 1 tie-break mismatch),
  0 incorrect_clashing, 6 review/clarification (all 6 correct stops). E2E 40.0%, Top-1 best
  82.5%, Top-1 feasible 100%, Violation macro-F1 0.944.
- For reference, A3I-1 on 3.1 flash-lite (`results/dev-dryrun-a3i1-dev40-2026-11-29`, earlier
  today): 4 correct, 22 incorrect_feasible, 8 incorrect_clashing, 6 review/clarification
  (E2E 10.0%, macro-F1 0.849). The two runs differ only in the model (and the pacer).

## 2026-11-29: A2 dev dry run 2 (grammar only), at commit 71ff167

- Purpose: confirm A2 on the 40 dev cases after commits 8f7af27 and b815336. No model calls.
- Folder `results/dev-dryrun-a2-dev40-run2-2026-11-29`.
- Engine `5ccaad54aa7c8af6674b925cfec6663d40a7acab7c3d7ba68fd785a4d749b466`,
  A2 `5dcd7b943750de88b12c150491495fa4979d48deabb29cfc5857b92f997377e2`.
- `predictions.jsonl` SHA-256 `6e9cfbc9a966eb773aa8642bc7069d67136e34d96cbd35e0a316d684df052361`.
- Result: 34 correct, 0 incorrect, 6 review/clarification (E2E 85.0%, macro-F1 1.000).
- Against A2 in `results/dev-dryrun-a2-a4-dev40-2026-11-29` (earlier today, before 8f7af27):
  status, intent, plan labels and selection identical on all 40 cases; `status_reason` changed
  only on dev_S5_001 and dev_S5_005 (`;unsupported:vague_time`) and dev_S5_003
  (`;unsupported:contradictory_order`).
- Against A4 dev dry run 4: predictions identical in status, intent, plan labels and selection
  on all 40 cases.

## 2026-11-29: A1 dev dry run (oracle form, sequential greedy), at commit f0264dc

- Purpose: first recorded A1 run on the 40 dev cases in `results/`. No model calls. A1 gets the
  reference intent's form fields (the approved A1-only exception); cases whose form cannot be
  represented end as `no_form_representation`.
- Folder `results/dev-dryrun-a1-dev40-2026-11-29`, run through `evaluation.runner._run_one`.
- Engine `5ccaad54aa7c8af6674b925cfec6663d40a7acab7c3d7ba68fd785a4d749b466`,
  A1 `fffff89c016061ebf297ea7398dfb86b0eb2158664122e67738ec81c396a06f7`
  (`a1-form-sequential-greedy-stateless`).
- `predictions.jsonl` SHA-256 `8004b28367bf239adf759c4f12b410c76a3dacbbd981a9f251439ae19f9ce91f`.
- Result: 10 correct, 5 incorrect_feasible (suboptimal plan), 18 incorrect_clashing (16 clashing
  top-1 plan; dev_S4_005 and dev_S4_006 returned a plan when every plan has a violation),
  7 unsupported_input (no form: dev_S5_001–005, dev_S6_001, and dev_S6_003 whose window ends
  after midnight). E2E 25.0% on all 40; 30.3% on the 33 form-representable cases.
- The 10 correct include dev_S4_001–004, where every plan has a violation and A1 found no
  non-overlapping slots, so it returned no plan.

## 2026-11-29: quota guard, run driver and the test-200 freeze tag

Prepared for the held-out run on `test_200_pack.json` (user request: items 1–3).

1. Quota guard. An HTTP 429 still left after the transport retries (A4 fallback, A3I-0
   generate or token count) is journalled as `quota_exhausted` and raises
   `GeminiQuotaExhausted` (`evaluation/runner.py`). `_run_one` lets it through, so the run stops
   without saving that case and can be resumed; before this, A4 would have run that case
   grammar-only. Other provider failures (timeouts, 5xx) still degrade as before.
   Tests: `tests/test_quota_guard.py`.
2. Driver `evaluation/run_conditions.py`: runs chosen conditions through `run_evaluation`
   (manifest, resume, scoring). It refuses the test pack on an uncommitted tree, refuses a
   folder that already holds a run (without `--resume`), records the commit in
   `run_provenance.json`, and writes `gemini_check.json` listing every case whose last Gemini
   attempt was not ok (exit code 3 if any). Checked on dev A1/A2 in a scratch folder: same
   outcomes as the logged runs; refusals and resume behaved as intended.
3. Freeze tag `fyp2-test200-freeze-v1` on the commit that adds this entry. The held-out run must
   use that commit; any later code change before or during the run must be logged here.

None of these changes enters a config hash, so the hashes are as logged before:
engine `5ccaad54aa7c8af6674b925cfec6663d40a7acab7c3d7ba68fd785a4d749b466`,
A1 `fffff89c016061ebf297ea7398dfb86b0eb2158664122e67738ec81c396a06f7`,
A2 `5dcd7b943750de88b12c150491495fa4979d48deabb29cfc5857b92f997377e2`,
A4 `d2bfa413ed542ab490732d412a5d03e704faa55beaf3d09e689815ba90da772d`,
A3I-0 adapter `1b5826a51cec82e6793cec4a2dc4e588d1532d9fd06414463c6876c2678f7c94`
(base config `c0be4eab817d405d04f5c67e4fbcbc1391747437b8f6a532c758f53ddc291c73`).
Pack SHA-256: dev `72b50b7dffbd9196eed2345667a3d1a6cb92744204f826b3a3fc4efaa3b13ce5`,
test `40e06da175c1be88d88510f64252abd986e77d186990487a736812a2f20caecf` (both match SHA256SUMS).

Open before running A4/A3I-0 on the test pack: confirm the gemini-3.5-flash-lite daily limits in
AI Studio (about 350 requests and, for A3I-0, about 2.6 million tokens are expected).

## 2026-11-29: engine hash depended on line endings; freeze tag v2

- Problem found after tagging `fyp2-test200-freeze-v1` (commit 6936b8a): the engine version
  hash is taken from the raw bytes of `engine/{parser,snapshot,scheduler,pipeline}.py`. Git
  stores them with LF, but with `core.autocrlf=true` a checkout writes CRLF. The working copy
  used for every run logged today was mixed (parser.py and pipeline.py LF, scheduler.py and
  snapshot.py CRLF), so the logged engine hash `5ccaad54…` and the A1/A2/A4 hashes built on it
  cannot be reproduced from a clean checkout (a fresh checkout of v1 gave engine `44c4c2ab…`).
  The code content of those runs is exactly the committed content; only line endings differ.
- Fix: `.gitattributes` adds `engine/*.py -text`, so these files are always checked out exactly
  as stored (LF); scheduler.py and snapshot.py in the working copy were rewritten to LF (Git
  blob hashes unchanged). No code change.
- New hashes (all-LF engine sources, reproducible from any checkout):
  engine `23cf40cbadc125a4606ae9e3e1d5ba8f4b8ab159f6819beb5fc15680d217b1c9`,
  A1 `2af0f6cee560cf1b359faa768c3e5318012371516f5a6e5ea1abee17acfa5050`,
  A2 `44d59d5a02ac5c8419515907baa552e8378c05fbdaeb4d9caa8c3c20249c6fc4`,
  A4 `83b9bcf325bca390d027c6ebb9dd12ff3e96834e12cd9fd6f94f6b190ec65910`,
  A3I-0 adapter `1b5826a51cec82e6793cec4a2dc4e588d1532d9fd06414463c6876c2678f7c94` (unchanged;
  it does not depend on files).
- Check: A1 and A2 re-run on the 40 dev cases with the new hashes (scratch folder): all 80
  predictions identical to the logged A1 and A2 dev runs in status, reason, intent, plan labels,
  selection and presented plans. 132 tests pass.
- `fyp2-test200-freeze-v2` is tagged on the commit that adds this entry and supersedes v1. v1 is
  kept, not moved or deleted. The held-out run must use v2.

## 2026-11-29: held-out test-200 runs (A1, A2, A4, A3I-0) at fyp2-test200-freeze-v2

All four conditions ran on `test_200_pack.json` (option-a-pack-v3, SHA-256 `40e06da1…`) through
`evaluation.run_conditions`, at commit 3b17621 (`fyp2-test200-freeze-v2`) with a clean tree;
each folder's `run_provenance.json` records this. No code changed before or during the runs, and
none was resumed. Every config hash in the manifests matches the v2 values above: A1
`2af0f6ce…`, A2 `44d59d5a…`, A4 `83b9bcf3…`, A3I-0 adapter `1b5826a5…` (base `c0be4eab…`).

| Folder | Conditions | `predictions.jsonl` SHA-256 | `model_attempts.jsonl` SHA-256 |
| --- | --- | --- | --- |
| `results/test200-a1-a2-2026-11-29` (14:25 UTC) | A1, A2 | `be248cc4d38e2c8a87f6fe622da30671f66a182e8e4198aff7abe9915c6a36f0` | — (no model calls) |
| `results/test200-a4-2026-11-29` (14:32 UTC) | A4 | `df80c4bab8111dc6488aab7f44010fcec5d9e9de381f3abe5758a9d9b42ab2c3` | `f0d7fbbee17fdb8e6677b799ea4f132eab236e6fa695a436da31c4f288f854c9` |
| `results/test200-a3i0-2026-11-29` (14:48–15:40 UTC) | A3I-0 | `72f04ee6640d6d4f458f1a02bae05249b376ffa986e6101dc2174dcbccba70c2` | `aeebab4297e3521ed09a6c20cd6fdbe9bf0c82575dd098fff2eed5f75bfee17f` |

Gemini: A4 called the fallback on 139 cases, all first attempts `ok`, no retries. A3I-0 made
201 generate calls for 200 cases (one validation retry: test_S4_006 omitted 41 plan indices), no
transport errors or quota stops; about 2.55 million tokens (1.38M prompt, 1.07M thinking, 0.10M
output), largest output 1,034 tokens. `gemini_check.json` is empty in both folders.

Results on all 200 cases:

| Condition | correct | incorrect_feasible | incorrect_clashing | review/clarification | unsupported_input | E2E | Top-1 best | Top-1 feas | Intent EM | Viol. macro-F1 |
| --- | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: |
| A1 | 24 | 31 | 105 | 0 | 40 | 12.0% | 12.0% | 34.4% | — | — |
| A2 | 159 | 1 | 10 | 27 | 3 | 79.5% | 80.0% | 94.1% | 81.5% | 0.999 |
| A4 | 159 | 1 | 10 | 27 | 3 | 79.5% | 80.0% | 94.1% | 80.0% | 0.999 |
| A3I-0 | 64 | 99 | 10 | 27 | 0 | 32.0% | 78.5% | 94.2% | 81.5% | 0.918 |

On the 160 `form_representable` cases, E2E is A1 15.0%, A2 96.9%, A4 96.9%, A3I-0 37.5%.

- A1: 31 suboptimal plans; 105 incorrect_clashing (85 clashing top-1 plan, 14 plan returned when
  every plan has a violation, 6 no plan although a feasible one exists); 40 no form (the S5 and
  S6 cases).
- A2: wrong on test_S1_021 (intent mismatch), test_S2_039 (clashing top-1 plan) and
  test_S2_023 (no plan although a feasible one exists), and completed 8 ambiguous cases
  (test_S5_001, 006, 011, 016; test_S6_002, 006, 010, 014). The 27 stops include
  test_S2_024 and test_S2_027 (the known `vague_time` side effect, the 1.2% false abstain).
  test_S6_004, 008 and 012 are outside the research categories.
- A4: the same outcome as A2 on every case. Only the intent differs, on test_S5_001, 006 and
  011: each says "at 3" without am/pm, and the fallback proposed start 15:00, which the reference
  intent does not have. Selected plans are unchanged.
- A3I-0: 90 cases labelled a clashing decoy plan feasible (`mislabelled_decoy_plan`), 6
  suboptimal plans, 3 intent mismatches; 9 completed ambiguous cases and 1 plan returned when
  every plan has a violation. Same pattern as the dev run.

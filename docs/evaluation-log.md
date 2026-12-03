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

## 2026-11-30: held-out real-user runs (A1, A2, A4, A3I-0) on real-user-pack-v1

All four conditions ran on `real_user_55_pack.json` (real-user-pack-v1, 55 cases: 30
`form_representable`, 25 ambiguous; SHA-256 `a3a12585e0eec8023def80191158485e040e6f384574b66640f2bec50d912354`,
matches SHA256SUMS) through `evaluation.run_conditions --pack real`, at commit 4046bf8 with a
clean tree; each folder's `run_provenance.json` records this. Config hashes in the manifests
match the v2 values: A1 `2af0f6ce…`, A2 `44d59d5a…`, A4 `83b9bcf3…`, A3I-0 adapter `1b5826a5…`
(base `c0be4eab…`). A1/A2, A4 and A3I-0 were run one after another, each in its own folder.

| Folder | Conditions | `predictions.jsonl` SHA-256 | `model_attempts.jsonl` SHA-256 |
| --- | --- | --- | --- |
| `results/real55-a1-a2-2026-11-30` (19:52 UTC 29 Nov) | A1, A2 | `24de41a0fa4d04b9517ee4a14c07d158f018009f2cbe81146fde8a8eb9081d4a` | — (no model calls) |
| `results/real55-a4-2026-11-30` (19:54–19:57 UTC) | A4 | `92b066eeba1e4b6f2ff66177bacd58145ffa7daca6cf243e3bc9962f6aad1f2a` | `977824d97f4d92aa28b8eb1edd03f1a3bedec8200cd8b1c69893ddcde26b7f03` |
| `results/real55-a3i0-2026-11-30` (19:58–20:20 UTC, resumed 20:22–20:24 UTC) | A3I-0 | `d76814b8c866d95be63d39a20d6edac6a2a69beb27aba29318c567ac590bd829` | `927bb0e0f5fd79fc75828d0cb780ee5ff84597e42c808fab9a408997ac014014` |

### A3I-0 network dropout and the partial rerun

Between about 20:07 and 20:11 UTC the network failed (`getaddrinfo failed`, then
`WinError 10054` connection resets). Six A3I-0 cases were affected:

- real_23_R11_S: attempt 1 returned `schema_invalid` (duplicate plan index); the validation
  retry (attempt 2) failed with a connection reset, so the case was saved as `unavailable`.
- real_24_R11_L, real_25_R12_S, real_26_R12_L, real_27_R13_S, real_28_R14_S: `count_tokens`
  failed before any generate call. Because of a bug, a failed count returned the same `None` as
  a real overflow, so these five were saved as `unavailable` / `context_cannot_fit`, and
  `_gemini_check` skipped `count_tokens` rows, so `gemini_check.json` did not list them.

The run exited with code 3 (real_06, real_23, real_40 not ok). With the user's approval the
six predictions and their 7 `model_attempts.jsonl` rows were removed (55 → 49 and 63 → 56 lines),
and the run was resumed with `--resume` on the same folder and commit; `resume_log.jsonl`
records 49 kept and 6 run, and `run_provenance.json` has a second line with `resume: true` at
4046bf8. The untouched first-run folder is kept as `results/real55-a3i0-2026-11-30-pre-resume`
(`predictions.jsonl` `82f143a1417ca84993dd902d6c863035c05f068f4f5a69198ff6b5741e905f7f`,
`model_attempts.jsonl` `534addd62978423feeefbeeabafb9d736c8c614fa8b6e5ff4f027f5ea24612c4`).

Note on real_23: it already had one model answer (schema_invalid) before the dropout, and the
rerun gave it two fresh attempts; the rerun's first attempt was `ok` (outcome
`incorrect_feasible`). The other five had no model answer before the rerun.

After the resume, every case has a model answer. Rerun outcomes: real_23 and real_28
incorrect_feasible; real_24, 25, 26 review (vague or approximate time); real_27 clarification
(no date).

The bug was fixed after the runs in cebf9be (a failed count is now `unavailable`/`timeout` with
a `count_tokens …` reason and is listed by `_gemini_check`). No saved prediction depends on the
fix, and no config or engine hash changed.

### Gemini

- A4: the fallback was called on 34 cases; 35 calls, one validation retry (real_11_R05_S,
  JSONDecodeError on attempt 1, then ok). About 26k prompt and 1.2k output tokens. No transport
  errors. `gemini_check.json` is empty.
- A3I-0 (final journal): 62 generate calls for 55 cases, 53 ending `ok`; one 503 transport
  retry (real_06). Validation retries on real_06, 17, 28, 29, 40, 48 and 50 (6 duplicate plan
  index, 1 missing 15 indices); real_17, 28, 29, 48 and 50 succeeded on attempt 2. real_06_R02_L
  and real_40_R20_S failed both attempts (duplicate plan index) and stay `schema_invalid`, which
  is why the run still exits with code 3. About 0.75 million tokens (393k prompt, 333k thinking,
  27k output), largest output 1,299 tokens.

### Results

All 55 cases:

| Condition | correct | incorrect_feasible | incorrect_clashing | review/clarification | unsupported_input | technical_failure | E2E | Top-1 best | Top-1 feas | Safe abstain | Intent EM | Viol. macro-F1 |
| --- | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: |
| A1 | 0 | 16 | 14 | 0 | 25 | 0 | 0.0% | 0.0% | 53.3% | 0.0% | — | — |
| A2 | 14 | 3 | 13 | 25 | 0 | 0 | 25.5% | 30.9% | 56.7% | 72.0% | 27.3% | 0.950 |
| A4 | 18 | 2 | 16 | 19 | 0 | 0 | 32.7% | 36.4% | 55.6% | 64.0% | 38.2% | 0.962 |
| A3I-0 | 6 | 20 | 5 | 22 | 0 | 2 | 10.9% | 32.7% | 83.9% | 88.0% | 29.1% | 0.873 |

On the 30 `form_representable` cases:

| Condition | E2E | Top-1 best | Top-1 feas | Mean regret | Intent EM | Coverage | False abstain |
| --- | :-: | :-: | :-: | :-: | :-: | :-: | :-: |
| A1 | 0.0% | 0.0% | 53.3% | 0.228 | — | 100.0% | 0.0% |
| A2 | 46.7% | 56.7% | 73.9% | 0.000 | 46.7% | 76.7% | 23.3% |
| A4 | 60.0% | 66.7% | 74.1% | 0.000 | 60.0% | 90.0% | 10.0% |
| A3I-0 | 20.0% | 60.0% | 92.9% | 0.099 | 46.7% | 93.3% | 0.0% |

- A1 (form_representable): 16 suboptimal plans; 14 incorrect_clashing (10 clashing top-1 plan,
  2 plan returned when every plan has a violation, 2 no plan although a feasible one exists).
  The 25 ambiguous cases have no form (`unsupported_input`).
- A2 (form_representable): 7 false abstentions (real_41, 46, 47, 50 `missing:date`; real_23,
  32 `vague_time`; real_30 `approximate_time`), 5 intent_candidate_mismatch, 2 intent_mismatch,
  2 clashing top-1 plans. Ambiguous: 18 stopped, 7 completed.
- A4 vs A2: A4 is correct on real_42, 46, 47 and 51, where A2 is not, and never the reverse.
  The fallback got past A2's four `missing:date` stops: real_46 and 47 then correct, real_41
  and 50 incorrect_clashing (intent_candidate_mismatch). It also fixed real_42 (A2 clashing
  top-1) and real_51 (A2 intent_mismatch). real_23, 30 and 32 still stop on the time. It
  completed 9 ambiguous cases (A2: 7) and has 7 intent_candidate_mismatch.
- A3I-0 (form_representable): 10 intent mismatches, 8 suboptimal plans, 2 mislabelled decoy
  plans, 2 no plan although a feasible one exists, 2 schema_invalid; no false abstentions.
  Ambiguous: 22 stopped (14 review, 8 clarification), 3 completed.
- Compared with test-200, every condition drops sharply on real users, mainly in intent
  extraction (form_representable intent EM: A2 96.9% → 46.7%, A4 96.9% → 60.0%,
  A3I-0 97.5% → 46.7%).

## 2026-12-01: A4 fallback v2 — locked services become a floor

Change, specified by the user as an engine fix (the fallback could never add a service once the
grammar had locked one):

1. `engine/pipeline.py`: a `services` proposal is no longer ignored when services are locked.
   `_extend_locked_services` adds the proposed services that are canonical names and not
   already locked, when the proposal's `source_quote` contains at least one unresolved word.
   Locked services are always kept; the three-service cap is checked afterwards as before.
   Every other locked field is still immutable.
2. `evaluation/adapter.py`: the A4 prompt says locked `services` may be incomplete, that a
   clearly named missed service (for example a misspelling) may be added with the full list,
   and that no service may be added for wording that could mean more than one service. The
   examples in the prompt are generic. `config_id` `a4-meaning-fallback-v1` → `-v2`.
3. `tests/test_pipeline_checks.py`: six tests for the new rule, on made-up requests.
4. `docs/iars-conditions.md`: A4 merging rules and config ID updated.

Held-out material seen before and during this change (all real-user-pack-v1):

- The user's failure analysis that prompted it quotes the request texts of real_41_R20_L
  ("tomrrow, … badminton, and swiming …"), real_32_R16_S ("… this Thursday evening 6pm …") and
  real_22_R10_L ("… hit a gym first 9am … beauty stuff …").
- While checking that analysis, these were read: the same three request texts and their
  `expected_status`; the annotation note of real_22_R10_L; the request text and
  `expected_status` of real_34_R17_S ("swiming and gym tmrw mornign 9am", found by a word
  search); and the logged A1, A2, A4 and A3I-0 status, status reason and extracted services of
  real_41_R20_L, real_32_R16_S and real_22_R10_L.
- Real-user results for A4 v2 should be read with this in mind: the change targets the
  real_41_R20_L failure type (a missed second service), and it was checked live only on four
  made-up requests.

Hashes with this change: engine `edcd63ad5c914c1cfe98a9bcdee4cc824f436dc5c8b509543107e1d454833416`,
A1 `c1785e5af035b83f386e4dd0612156e54166494af2e077507ab9753a404b8770`,
A2 `74d02b69e6d6d2e901d17959c5351854ac69b51ffcae155f117dfdd61c61fc13`,
A4 `7aa0ce5dd468feacdc555dd561b34894e33293a3264c70429d15159956cbc352`,
A4 fallback `93f19589d6b05a534a722c9c6ccbcb3a92a302100ee62f0f970083003d2f9f84`.
A1 and A2 change hash only because the engine source changed; their code path does not reach
the new rule (A2 passes no fallback).

## 2026-12-01: A4 v2 runs on dev-40 and test-200, at commit 331ac36

Both runs used `evaluation.run_conditions` at commit 331ac36 with a clean tree (recorded in
each folder's `run_provenance.json`); the manifests carry A4 `7aa0ce5d…` (fallback
`a4-meaning-fallback-v2`, `93f19589…`). Neither run was resumed.

| Folder | Pack | `predictions.jsonl` SHA-256 | `model_attempts.jsonl` SHA-256 |
| --- | --- | --- | --- |
| `results/dev-a4-v2-dev40-2026-12-01` (11:32 UTC) | dev | `6f6456e19993286991e40e5a3b7e790a85099826a1fe09af72fa6830753d9ffd` | `89c858722ff58054a2f5de889d0c18e708f9979e133e9ed447bc13a15db3b568` |
| `results/test200-a4-v2-2026-12-01` (11:34 UTC) | test | `e7e779394caf4507db4d96fa737c6790ee7e492a2408af80b5d8b5a8171b67e2` | `15e55f174405bf5dff6ccc70e82e1df22c52c6a315a783deda97894d7dcadf06` |

Gemini: the fallback was called on 28 dev and 139 test cases, every first attempt `ok`, no
retries or transport errors (about 25k + 124k prompt and 0.3k + 1.5k output tokens).
`gemini_check.json` is empty in both folders.

- Dev: `predictions.jsonl` is byte-identical to A4 dev dry run 4 (v1): 34 correct, 0 incorrect,
  6 review/clarification (E2E 85.0%).
- Test: outcomes identical to the v1 held-out run on all 200 cases (159 correct, 1
  incorrect_feasible, 10 incorrect_clashing, 27 review/clarification, 3 unsupported_input;
  E2E 79.5%, Top-1 best 80.0%, Top-1 feasible 94.1%, macro-F1 0.999). Intent EM 80.0% → 82.0%.
- Only test_S6_002, 006, 010 and 014 changed, in the extracted services alone. Each misspells
  its first service ("Badminotn", "Swimmimg", "Harri cut", "Hiar cut"); v1 extracted only the
  second service, v2 adds the misspelled one, which matches the reference intent. All four stay
  `incorrect_clashing`: they are S6 "typo in the first service name" cases whose gold status is
  `clarification`, and A4 (like A2) completes them.
- Labelling note: the synthetic packs mark a misspelled service as needing clarification,
  whereas real-user-pack-v1 marks real_41_R20_L ("swiming") as `completed`. A4 v2 now reads the
  misspelled service in both, so it scores against the first and for the second.
- Check (scratch folder, not kept): A1 and A2 re-run offline on dev-40 and test-200 with the new
  engine hash give predictions identical to the logged A1/A2 runs on all 480 case-conditions.

## 2026-12-01: A4 v2 run on real-user-pack-v1, at commit 27fcfe5

- `evaluation.run_conditions --pack real --conditions A4`, clean tree at 27fcfe5 (the code is
  as 331ac36; 27fcfe5 only adds the log entry above). Not resumed.
- Folder `results/real55-a4-v2-2026-12-01` (11:51 UTC). `predictions.jsonl` SHA-256
  `dd28eba5fb48db65f104632601ed8033ff2a995ccef89916ea8f901c17e08a4e`, `model_attempts.jsonl`
  `bc0dcad6995e35d47158eb91e99ddaf89b0d5b1f25659778fc8e5bada77abaf2`.
- Gemini: the fallback was called on 34 cases; 35 calls, one validation retry
  (real_47_R23_L: attempt 1 quoted "a week from now", not a verbatim substring; attempt 2 `ok`
  with no proposals). About 29k prompt and 1.1k output tokens. `gemini_check.json` is empty.

Results (v1 = `results/real55-a4-2026-11-30`):

| Stratum | correct | incorrect_feasible | incorrect_clashing | review/clarification | E2E | Top-1 best | Top-1 feas | Safe abstain | False abstain | Intent EM | Viol. macro-F1 |
| --- | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: |
| all 55, v1 | 18 | 2 | 16 | 19 | 32.7% | 36.4% | 55.6% | 64.0% | 10.0% | 38.2% | 0.962 |
| all 55, v2 | 21 | 3 | 10 | 21 | 38.2% | 43.6% | 70.6% | 68.0% | 13.3% | 41.8% | 0.973 |
| 30 form_representable, v1 | — | — | — | — | 60.0% | 66.7% | 74.1% | — | 10.0% | 60.0% | — |
| 30 form_representable, v2 | 21 | 3 | 2 | 4 | 70.0% | 80.0% | 92.3% | — | 13.3% | 70.0% | 0.973 |

Twelve cases changed:

- Added service, now correct (5): real_05_R02_S (+Hair), real_09_R04_S (+Facial),
  real_28_R14_S (+Gym), real_34_R17_S (+Swimming), real_41_R20_L (+Swimming). All five were
  `intent_candidate_mismatch` in v1.
- Added service, outcome unchanged (2): real_50_R25_S (+Hair, still incorrect_clashing);
  real_36_R18_S (+Hair, still stops on `missing:date`).
- Other fields changed between runs, not through the new rule (5):
  - real_06_R02_L: Gemini proposed `distance` 10, which v1 did not; correct → incorrect_feasible.
  - real_47_R23_L: the date was not settled (see the validation retry above); correct →
    clarification `missing:date` (a false abstention).
  - real_11_R05_S: v1's date (2025-07-15) was not proposed again; incorrect_clashing →
    clarification `missing:date`.
  - real_12_R05_L: an `order` ["Gym", "Hair"] was accepted; still incorrect_clashing.
  - real_49_R24_L: v1's time {"start": "09:00"} was not proposed again; still
    incorrect_feasible.
  The v2 prompt is longer and the model is not deterministic even at temperature 0, so these
  differences cannot be attributed to the prompt change alone.
- Net: +5 correct from the new rule, −2 from the other differences (18 → 21).
- Held-out caution: the change was designed after reading real_41_R20_L (see the entry
  "A4 fallback v2 — locked services become a floor"), and real_34_R17_S's request text had been
  read too. Without those two, the rule still turns real_05, real_09 and real_28 correct.

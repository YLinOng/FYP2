# How each evaluation condition works

This document explains, step by step, what A1, A2, A3I-0 and A4 do with one benchmark case in
this repository (FYP2), and how each result is scored. It describes the code as it is. FYP2 has
no separate protocol document, so if the code changes, this document should be corrected.

Code: [`evaluation/adapter.py`](../evaluation/adapter.py) (all four conditions),
[`evaluation/LLM_only_config.py`](../evaluation/LLM_only_config.py) (A3I-0 settings),
[`evaluation/runner.py`](../evaluation/runner.py) (inputs, order, outputs) and
[`evaluation/scoring.py`](../evaluation/scoring.py). A1, A2 and A4 use the engine in
[`engine/`](../engine/): [`parser.py`](../engine/parser.py), [`snapshot.py`](../engine/snapshot.py),
[`scheduler.py`](../engine/scheduler.py) and [`pipeline.py`](../engine/pipeline.py).

## What every condition receives

The evaluation input is a case pack, currently `data/option_a/pack/option-a-pack-v3/`
(`dev_40_pack.json`, `test_200_pack.json`), built on world snapshot v3: 40 real Klang Valley shops
(see the README). Each case gives the conditions only a `CaseInput`
([`runner.py:39-49`](../evaluation/runner.py#L39-L49)):

- the customer's request text;
- the scenario clock (15 July 2025, 09:00 Malaysia time, for every case);
- the candidate slots: each has service, vendor ID and name, package, date, start and end,
  price, review score and `distance_from_kl_km`;
- vendor opening hours and the public shop catalogue;
- the stored TomTom travel matrix (`data/travel_matrix/tomtom_matrix.json`, profile
  `tomtom-v1-car-no-traffic-v1`), loaded once and attached to every case. Each directed vendor
  pair has `travel_minutes` (whole minutes, rounded up) and `distance_km` (road distance).

The environment is **stateless**: there are no existing bookings, no customer history, and no
staff or resource IDs. No condition receives the reference answer (canonical intent,
feasibility labels, utilities or best plan). The runner saves every prediction to
`predictions.jsonl` before it opens any reference
([`runner.py:287-326`](../evaluation/runner.py#L287-L326)). The one exception is A1's form,
described below.

**A plan** is one candidate slot for each requested service. **The plan universe** is every such
combination. In pack v3, a case's candidate slots form exactly the reference universe (the
product of the per-service slot counts equals the number of reference plans in every case with
slots). A plan's ID is its slot IDs sorted and joined with `|`, so every condition and the
reference name plans the same way.

A plan is **feasible** when none of these four violations applies, and **clashing** otherwise
([`common/constants.py`](../common/constants.py), [`scheduler.py:215-294`](../engine/scheduler.py#L215-L294)):

| Code | Meaning |
| --- | --- |
| `customer-overlap` | Two services in the same plan overlap in time |
| `travel-buffer` | For two consecutive services, the gap between the first one's end and the next one's start is shorter than the TomTom `travel_minutes` between their vendors (0 for the same vendor) |
| `budget` | The total price is above the stated budget (equal is allowed) |
| `distance` | A service's `distance_from_kl_km` is above the stated limit (equal is allowed) |

Intervals are half-open: a service ending at 10:00 does not overlap one starting at 10:00.
Opening hours, service length and the request's time windows are not violations; they decide
which slots are candidates in the first place.

**Visit order for travel** ([`scheduler.py:112-142`](../engine/scheduler.py#L112-L142)): services
the customer put in a stated order keep that order; every other choice goes to the
earliest-starting slot. A stated order the times contradict therefore gives a negative gap and a
`travel-buffer` violation.

**Ranking** of feasible plans uses the fixed utility
`U = 0.6 × review quality + 0.4 × proximity`, where review quality is
`(mean review score − 1) / 4` and proximity is
`max(0, 1 − total road km between consecutive services / 20)`. Ties go to the lower total price,
then the earlier first start, then the sorted slot IDs. Utility is rounded to 12 decimals before
comparing, so floating-point noise cannot break an exact tie.

**The reference** (gold labels and best plan) is built separately by
[`builder/verify_cpsat.py`](../builder/verify_cpsat.py), which reads the TomTom matrix JSON
directly rather than through `engine/` or `common/travel_matrix.py`, so the gold stays
independent of the runtime code. There is no CP-SAT cross-check at evaluation time.

## A1: structured form, sequential greedy

A1 is the weak baseline. It does no language understanding and no joint checking.
Code: [`adapter.py:252-357`](../evaluation/adapter.py#L252-L357).

1. **Input.** A1 does not read the request text. Its form is the reference canonical intent,
   copied by the runner ([`runner.py:137-138`](../evaluation/runner.py#L137-L138)); this is the
   A1-only exception. Feasibility labels, utilities and the best plan are never copied. A case
   marked `form_representable: false` gives A1 no form, and the result is
   `no_form_representation`. In the test pack these are the 40 S5 and S6 cases (25 S5 review or
   clarification cases, 15 S6 cases including the four midnight cases that complete).
2. **Translate the form** ([`adapter.py:97-138`](../evaluation/adapter.py#L97-L138)). The
   reference `time_window` (minutes) becomes `HH:MM` start and end, and `order_edges` become a
   service sequence (topological sort).
3. **Candidates.** The form is bound to the case's slots with the same binding as A2 and A4
   (A2 step 4 below): same service set, then date, time window and named shop. There is no cap
   on slots per service. If the service set does not match, the result is `needs_review`
   (`form_did_not_bind_to_candidates`).
4. **Choice.** Services are taken in the form's order, then in the form's service list order
   ([`adapter.py:72-95`](../evaluation/adapter.py#L72-L95)). For each service, A1 takes the
   earliest slot (by start, vendor, package, slot ID) that starts at or after the previous chosen
   slot's end. It never goes back to try another choice.
5. **Output.** One plan, or no plan if a service has no slot or no slot starts late enough.

A1 never checks travel time, budget or distance, and it ignores the utility ranking. Because it
always schedules services in list order, it can miss a feasible plan in which a later-listed
service comes first. It produces no feasibility labels and no intent, so it is left out of intent
and classification metrics. It is correct when its plan is the reference-best plan, or when it
returns no plan and no feasible plan exists.

## A2: grammar parser, no model

A2 is the full engine with the Gemini fallback switched off.
Code: [`adapter.py:569-637`](../evaluation/adapter.py#L569-L637), which calls
[`StatelessIARSEngine.parse_and_plan_snapshot`](../engine/pipeline.py#L205-L348) with
`fallback=None`.

1. **Parse** ([`parser.py:443-717`](../engine/parser.py#L443-L717)). `parse_request` reads the
   request text with the scenario clock and the shop catalogue. It works in a fixed order, and
   each step blanks out the words it used so later steps cannot reuse them:
   1. a full shop name from the catalogue (locked as `shop`);
   2. outside-scope words (for example karaoke, tennis, car wash), which stop the parse;
   3. unsupported conditions: recurring, group and waitlist wording;
   4. services, from the six research categories and their synonyms;
   5. order: an order header ("in this order: A, B"), a back-reference ("in that order"),
      ordering words between services ("A then B", "B after A"), or "A first" with two services.
      Contradictory or unchainable orders become tentative. A contradictory order ("A before B
      … B before A") is also recorded as the unsupported condition `contradictory_order`;
   6. date: a calendar date, a relative day ("tomorrow", "tmr") or a weekday. A non-existent
      date, "last Friday", or a weekday right beside a date that disagrees with it becomes
      tentative, and is also recorded as an unsupported condition (`invalid_calendar_date`,
      `past_date_phrase` or `contradictory_date`);
   7. time: an explicit range, "after X" or "before X". "Around 3pm" becomes tentative and is
      also recorded as the unsupported condition `approximate_time`. When no time was locked,
      vague words (morning, afternoon, evening, lunch, after work, tonight and others) make time
      tentative and are recorded as `vague_time`. The vague-word check reads the whole request,
      so a greeting such as "Good morning" also counts, and a daypart beside an unreadable range
      ("afternoon between 12 and 5") stops the request too;
   8. budget (RM/MYR) and distance (km);
   9. "any vendor is fine" wording, which adds no constraint and is only blanked out.

   Each resolved value is **locked** with the exact words it came from. Whatever text is left,
   after removing filler words, is kept as the **unresolved** words.
2. **Stop if outside scope.** A service outside the six categories gives
   `outside_research_scope`.
3. **Checks and review gate** ([`pipeline.py:276-318`](../engine/pipeline.py#L276-L318)).
   Tentative values are dropped (not used). Then:
   - more than three services, a past date or an invalid date gives `clarification`;
   - a missing service or date, any tentative field, or an unsupported condition stops the run.
     The result is `needs_review` when services and a date were found, otherwise
     `clarification`. Nothing is scheduled and no simulated customer answers.

   Unresolved words alone do not block A2. The contradiction, date and time conditions from
   steps 1.5, 1.6 and 1.7 do not change A2's status or intent (the tentative field already stops the
   run); they only add `unsupported:<name>` to `status_reason`, and they stop A4's fallback.
4. **Bind to candidates** ([`snapshot.py:175-241`](../engine/snapshot.py#L175-L241)). The parsed
   services must be exactly the case's service set; otherwise the result is a completed but wrong
   decision (`intent_candidate_mismatch`), not a clarification. For each service, keep the slots
   on the parsed date that fit the whole-visit and per-service time windows and, if a shop was
   named, belong to that shop. A window whose end is at or before its start runs past midnight
   (for example 21:00–01:30). There is no 12-slot cap (`max_slots_per_service=None`).
5. **Classify every plan** ([`scheduler.py:308-341`](../engine/scheduler.py#L308-L341)). Every
   combination of the bound slots is checked against the four codes, using the stored TomTom
   matrix and each slot's `distance_from_kl_km`. If any service has no slot left, there are no
   plans and no selection.
6. **Rank** the feasible plans by the fixed utility. The top plan is the selection.
7. **Output.** The extracted intent, every plan labelled feasible or clashing with its codes,
   and the selected plan.

## A4: grammar parser with the Gemini meaning fallback

A4 is A2 with one difference: the fallback is on. Everything after the fallback (checks, review
gate, binding, classifier, ranking) is the same code, so A2 versus A4 measures the fallback alone.
Code: the same lines as A2, with a `GeminiMeaningFallback`
([`adapter.py`](../evaluation/adapter.py), settings in `A4FallbackConfig`) passed as the fallback.

1. **Grammar first.** The same parser runs. The model is called only when a service or date is
   missing, a field is tentative, or unresolved words remain while at least one of the six
   intent fields is still unlocked (`needs_fallback`,
   [`parser.py:286-296`](../engine/parser.py#L286-L296)). Otherwise A4 behaves exactly like A2.
   An outside-scope request or one with an unsupported condition (including the contradictory
   order, date and time conditions of A2 steps 1.5–1.7) never calls the model, so A4 never
   settles a vague or approximate time. Neither does a
   request whose locked facts already stop it: more than three locked services, or a locked date
   that is invalid or in the past (`_is_locked_hard_blocked`). Such a request goes straight to
   the review gate and ends exactly as in A2.
2. **One combined request.** Gemini receives the request text, the scenario clock, the locked
   facts, the unresolved words and the shop names it must not quote. It replies with proposals,
   each giving a field (`services`, `date`, `time`, `order`, `budget` or `distance`), a
   JSON-encoded value and the exact source words.
3. **Validation** ([`GeminiMeaningFallback._validate_proposals`](../evaluation/adapter.py)). If
   any proposal names a field outside the six above, has no string `value_json`, has a quote
   that is not an exact (case-sensitive) substring of the request text, or has a value that is
   not valid JSON, the whole reply is rejected and retried once. A proposal is dropped
   when every place its quote appears in the request overlaps a shop name the customer wrote
   there (catalogue names matched as whole words, ignoring case). Words that merely also occur in
   some catalogue name, such as "gym" or "hair", are kept. The number dropped is recorded in the
   attempt journal as `dropped_shop_quote_count`.
4. **Merging** ([`pipeline.py:231-274`](../engine/pipeline.py#L231-L274)).
   - A proposal for a locked field is ignored, whether it agrees with the grammar or not. Locked
     facts never change.
   - The one exception is `services`, where the locked list is a floor, not the whole list. The
     grammar locks every service it reads, but a service it cannot read (a misspelling, or a word
     outside the vocabulary) stays in the unresolved words. A `services` proposal may add such a
     service (`_extend_locked_services`) when every name it gives is canonical and its quote
     contains at least one unresolved word. Locked services are always kept, even if the proposal
     leaves them out, and the added ones follow them. A proposal that adds nothing, or whose
     quote uses only words the grammar already read, is ignored. The three-service cap is
     checked afterwards, so adding a fourth service still ends in `clarification`. The prompt
     tells the model it may add a missed service but must not add one for wording that could
     mean more than one service.
   - A proposal whose value does not have the field's canonical shape is ignored
     (`_is_valid_field_value`): `services` a non-empty list of names; `date` an ISO
     `YYYY-MM-DD` date; `time` a non-empty window with only `start` and/or `end`, each `HH:MM`
     (00:00–23:59, or 24:00), so one-sided windows like the grammar's "after 1pm" are valid;
     `order` a list of at least two names; `budget` and `distance` a non-negative number. A null
     value or a bare time such as `"15:00"` is therefore rejected, and a tentative field it was
     meant to settle stays tentative.
   - An `order` proposal is ignored unless its quote contains a sequencing cue (`_ORDER_CUE_RE`:
     before, after, afterwards, then, first/1st, second/2nd, third/3rd, last, followed, next,
     start/finish/end with, order, sequence, `->`, `=>`, `→`). A plain list of services joined
     by "and" or "also" is not an order; the prompt says so too.
   - Any other proposal is written straight into the intent as an assumption, and it settles a
     tentative field of the same name. There is no separate review of model proposals.
5. **Limits** ([`A4FallbackConfig`](../evaluation/adapter.py), `config_id`
   `a4-meaning-fallback-v2`; `v1` ignored every `services` proposal once services were locked). `gemini-3.5-flash-lite` (3.1 flash-lite before 29 Nov 2026), temperature 0, thinking level `MINIMAL`,
   JSON-schema output, 2,048 output tokens per attempt (thinking tokens count against this), at
   most two attempts, and one 60-second budget per case shared by both attempts. Each call may
   take at most 20 seconds, or the time left if less, but never under 10 seconds (Gemini rejects
   shorter call deadlines with `400 INVALID_ARGUMENT`). An attempt is not started with less than
   10 seconds of the budget left; it is logged as `budget_exhausted`. HTTP
   429/500/502/503/504 errors are retried up to 3 times with exponential backoff (2 s doubling,
   10 s cap, up to 1 s jitter). A retry happens only if at least 10 seconds of the budget would
   remain after the full backoff sleep; otherwise the error is raised without sleeping. Each
   failed call is logged as a `transient_retry` row. A timeout or an invalid reply
   uses the second attempt; any other provider error stops at once. Every attempt is recorded in
   the attempt journal with its token usage. All of these settings are part of A4's config hash.
   Every generate call, A4's and A3I-0's alike, first waits until at least 4.2 seconds have
   passed since the previous one in the same process (`_pace_genai_call`), to stay under the
   free tier's 15 requests per minute. The wait comes out of the case budget. The pacer is not
   part of any config hash.
6. **Failure is not fatal.** If the model times out, fails or replies invalidly twice, the
   fallback returns nothing and the run continues with only the grammar's facts. It then usually
   ends in review or clarification, or completes when the grammar alone was enough. A
   programming error (`AttributeError`, `TypeError`, `NameError`) is not treated this way: it is
   raised, so the case is recorded as `adapter_error` instead of silently running grammar-only.
   Nor is quota exhaustion: an HTTP 429 still left after the transport retries is logged as
   `quota_exhausted` and raises `GeminiQuotaExhausted`, which stops the whole run without saving
   that case, so it can be resumed later instead of being scored as grammar-only. Other
   failures still degrade; `evaluation.run_conditions` lists every such case in
   `gemini_check.json` after the run.
7. **Steps 3–7 of A2** follow unchanged. Unsupported conditions still block, because the model
   cannot remove them.

## A3I-0: the model does everything

A3I-0 is the LLM-only condition: Gemini both extracts the intent and classifies and ranks every
plan, with no grammar and no runtime checking. This is the only A3 configuration in FYP2. The
condition is still named `A3I-0` in results and comparisons; its current settings are revision 1
(`a3i-1-tomtom-4code`), which added the time window, the request status, the shared deadline and
the prompt's violation-code and tie-break wording. On 29 Nov 2026 the model moved from
`gemini-3.1-flash-lite` to `gemini-3.5-flash-lite`, matching A4, with no other change; the config
ID became `a3i-1-tomtom-4code-35fl`.
Code: [`adapter.py:661-1040`](../evaluation/adapter.py#L661-L1040), settings in
[`LLM_only_config.py`](../evaluation/LLM_only_config.py).

1. **Plans presented.** The candidate slots are grouped by service and sorted earliest-first.
   Unlike A2/A4, A3I-0 does not filter by date, time or shop. Every combination is numbered
   (index 0, 1, 2 …). A case with no candidate slots (the review and clarification cases) is
   still sent, with an empty plan list, so the model can return its own `request_status`.
2. **Fit the input** ([`adapter.py:841-904`](../evaluation/adapter.py#L841-L904)). A token count of
   the system prompt plus the request is made first (10 seconds). The allowance is
   8,000 + 1,463 (prompt overhead) − 600 (reserved output) = 8,863 input tokens. While the input
   is over this, the latest slot is dropped from the largest service pool (ties go to the
   alphabetically earlier service) and the count is repeated. A pool's only slot is never
   dropped; if it still does not fit, or the count fails, the result is `unavailable`
   (`context_cannot_fit`). A trimmed run is marked `universe_truncated`.
3. **Ask the model** ([`adapter.py:906-947`](../evaluation/adapter.py#L906-L947)). One forced
   function call (`submit_booking_evaluation`) carries the request text, the clock, the presented
   slots, the opening hours of the vendors involved, the TomTom matrix cut to those vendors, and
   the numbered plans. The system prompt spells out the stateless rules, each of the four codes,
   the travel ordering, the utility formula and the tie-break order, and tells the model to use the
   matrix and the given `distance_from_kl_km`, never coordinates or an assumed speed. Every schema
   field has a description. The intent's `time` is a whole-visit window `{start, end}` in 24-hour
   `HH:MM` (an end at or before the start ends the next day), or null.

   The prompt also gives the review gate in words, matching A2/A4's: `request_status` is
   `needs_clarification` for no service, no date, more than three services, a past or
   non-existent date, or a weekday that disagrees with the date; `needs_review` for a vague or
   approximate time, a contradictory order, or an unsupported condition (recurring, group,
   waitlist); otherwise `complete`.

   All generate calls for a case share one deadline. Each call's timeout is the time left, but
   never under 10 seconds (the Gemini minimum); a call is not started with less than 10 seconds
   left, and the case ends as `timeout`. HTTP 429/500/502/503/504 errors are retried up to 4 times
   with exponential backoff (2 s doubling, 30 s cap, up to 1 s jitter). A retry happens only if at
   least 10 seconds would remain after the full backoff sleep; otherwise the error is raised
   without sleeping. Every failed call is logged as a `transient_retry` row in
   `model_attempts.jsonl`. Each generate call first passes the shared 4.2-second pacer
   described in A4 step 5 (`count_tokens` calls are not paced).
4. **Validate, never repair** ([`adapter.py`](../evaluation/adapter.py), `_validate_and_build_prediction`).
   The reply must contain a valid `request_status`, an intent and, when the status is `complete`,
   the feasible plan indices in ranked order and every other index with at least one valid code,
   with each index exactly once. A failing reply is retried once with the error message; if it
   fails again the result is `schema_invalid`. Valid replies are used as they are; they are never
   checked against or corrected by the engine or the reference.
5. **Output.** `needs_clarification` gives `clarification` and `needs_review` gives
   `needs_review`; the plan lists are then not used. A `complete` reply whose intent has no
   services or no date is also `clarification`. Otherwise: the model's labels for every presented
   plan, its ranking, and its top plan (none if no plan is feasible). A timeout or exhausted
   deadline gives `timeout`; any other provider failure gives `unavailable`, except an HTTP 429
   left after the retries (in a generate or token-count call), which stops the run as in A4
   step 6.

| Setting | Value |
| --- | --- |
| Config ID | `a3i-1-tomtom-4code-35fl` |
| Model | `gemini-3.5-flash-lite`, temperature 0 |
| Output limit | 65,536 tokens |
| Thinking | Level `MEDIUM` |
| Deadline | 375 s per case, shared by all calls |
| Attempts | 2 (one validation retry), each with up to 4 transient-error retries |
| Input fit | 8,000 + 1,463 − 600 tokens |

The settings, prompt and schema are hashed together into the config hash written to the run
manifest.

## Outcomes

Every execution of every condition ends in exactly one outcome
([`scoring.py:383-574`](../evaluation/scoring.py#L383-L574)):

| Outcome | A1 | A2 / A4 | A3I-0 |
| --- | --- | --- | --- |
| `correct` | Its plan is the reference-best, or no plan when none is feasible | Exact intent, every plan labelled with the exact codes, and the reference-best selected (or none when none is feasible) | Same as A2/A4, on the plans it was shown |
| `incorrect_feasible` | Its plan is feasible but not the best | Any other completed decision whose top plan is feasible (wrong intent, a mislabelled plan, a worse plan, or `intent_candidate_mismatch`) | Same as A2/A4 |
| `incorrect_clashing` | Its plan clashes, it returned no plan when one was feasible, or a plan when none was | Any other completed decision: a clashing top plan, a wrongly missing plan, or a plan when none is feasible | Same as A2/A4 |
| `needs_review_or_clarification` | Its form does not bind to the candidates | `needs_review` or `clarification` | Model's `request_status` is not `complete`, or intent missing services or date |
| `unsupported_input` | No form (`no_form_representation`) | `outside_research_scope` | — |
| `technical_failure` | Adapter error | Adapter error | `unavailable`, `timeout`, `schema_invalid` or adapter error |

The `correct`, `incorrect_feasible` and `incorrect_clashing` rows apply to clear cases. A
condition that completes an ambiguous case (`is_ambiguous`: the reference expects review or
clarification) is always `incorrect_clashing` with reason `completed_ambiguous_case`, even when
it returns no plan; its intent and plan labels are still scored for the subtask metrics. Before
this rule, completing such a case with no plan counted as `correct`, because no plan is feasible
in an empty universe.

For the intent comparison, both sides are normalised first: services as a set, the date, the time
window in minutes, the order as a set of (earlier, later) pairs, budget and distance as numbers.
A plan the condition did not label counts as wrongly labelled. The `any_vendor_preference` field
is not compared.

**Strata** ([`scoring.py:586-630`](../evaluation/scoring.py#L586-L630)): `all`, `full_universe`,
`universe_truncated_matched`, `form_representable`, `feasible_exists` and `infeasible`. For A3I-0's
trimmed cases, A2's and A4's saved predictions are rescored on A3I-0's exact trimmed universe
without running anything again, with the best plan recomputed on that subset
([`runner.py:204-225`](../evaluation/runner.py#L204-L225)).

**Metrics** are computed per stratum: per-case flags in `score_case`
([`scoring.py:383-574`](../evaluation/scoring.py#L383-L574)), rates in `aggregate_stratum`
([`scoring.py:631-718`](../evaluation/scoring.py#L631-L718)).

Terms used in the table:

- *completed*: the condition returned a decision (a plan, or "no feasible plan"). Review,
  clarification, `unsupported_input` and `technical_failure` are not completed.
- *abstained*: the outcome is `needs_review_or_clarification`. `unsupported_input` and
  `technical_failure` are not abstentions.
- *clear* / *ambiguous*: the case's `is_ambiguous` flag (ambiguous = the reference expects review
  or clarification).
- *reference-best*: the feasible plan with the highest utility
  ([booking_rules.md](booking_rules.md): 0.6 × normalised review score + 0.4 × proximity), ties
  broken by lower total price, earlier first start, then slot IDs; none when no plan is feasible.
  On a trimmed universe it is recomputed on the plans shown.

| Metric (`tables.md` column) | Definition | Denominator |
| --- | --- | --- |
| E2E solve (`solving_rate`) | Cases with outcome `correct` | `n_total`: all cases in the stratum |
| Top-1 best (`top1_best_match_rate`) | Clear, completed cases whose selection equals the reference-best (both "none" counts when no plan is feasible). Unlike E2E, intent and plan labels are not checked | `n_total` |
| Top-1 feas (`top1_feasibility_rate`) | Completed cases whose selection is feasible, or is "none" when no plan is feasible. A completed ambiguous case always counts as not feasible | `n_comp`: completed cases |
| Mean regret (`mean_utility_regret`) | Mean of reference-best utility − selected utility (floored at 0), over completed clear cases whose selection is feasible and where a feasible plan exists. 0 means every feasible pick was the best | `n_feas`: those cases |
| Selective acc (`selective_accuracy`) | `correct` cases | `n_comp` |
| Coverage (`automation_coverage`) | Completed cases | `n_total` |
| False abstain (`false_abstention_rate`) | Clear cases that abstained | `n_clear` |
| Safe abstain (`safe_abstention_rate`) | Ambiguous cases that abstained. A1's `unsupported_input` (no form) does not count, so A1 is always 0% | `n_ambig` |
| Intent EM (`intent_exact_match_rate`) | Completed cases whose normalised intent equals the reference on all six fields (services, date, time, order, budget, distance). Abstentions and failures count as misses | `n_total` |
| Intent field F1 (`intent_field_f1`, `summary.json` only) | Per field, F1 = 2TP / (2TP + FP + FN) pooled over completed cases. Services count one TP/FP/FN per service; other fields count TP when equal, FP for a wrong or extra value, FN for a missing one (a wrong value is both FP and FN) | Completed cases |
| Feasible F1 (`plan_binary_feasible_f1`, `summary.json` only) | F1 for labelling a plan feasible, pooled over every evaluated plan of completed cases. A plan left unlabelled counts as labelled clashing with no codes | Plans of completed cases |
| Viol. macro-F1 (`plan_violation_macro_f1`) | Mean of the per-code F1 for `customer-overlap`, `travel-buffer`, `budget` and `distance`, each pooled over the same plans; a code with no TP, FP or FN is left out of the mean | Plans of completed cases |

Intent EM, the F1 scores and macro-F1 are not computed for A1 (`—` in the tables), because A1
uses the oracle form and labels no plans.

**Paired comparisons** (paired bootstrap and McNemar): A4 vs A2 on all cases, A4 vs A3I-0 on full
and on matched trimmed universes, and A4 vs A1 on form-representable cases.

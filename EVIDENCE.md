# EVIDENCE: AI traces (spec `traces-watchdog-spec.md` r2, part A: criteria 1-9, 22-24)

Branch `feat/traces`. Migration `hasc/db/migrations/011_ai_calls.sql`; tracing layer `hasc/traces.py` (`TracedTransport`, `links`, `reject`, `blank_old_replies`); admin views `hasc/web/ai_calls.py` with `ai_calls_partial.html` and `ai_call.html`. All tests are in `tests/test_traces.py` (fake transports and clocks, no network, no paid call); run `PYTHONPATH=. python -m unittest -v tests.test_traces`. Part B (watchdog, notify, scheduled task) is not in this PR; `blank_old_replies` is the function the watchdog will call.

| # | Criterion | Proof |
|---|---|---|
| 1 | A first-try read writes one `kind=read` row with model, prompt hash, tokens, cost, latency, raw reply, linked to its job and photo | `Reads.test_criterion_1_a_first_try_read_writes_one_linked_row` (through `jobs.run_pending`, so the links come from `process_job`, `jobs.py:102`) |
| 2 | Two invalid replies then ok: 3 rows, attempts 1-3, raw replies kept | `Reads.test_criterion_2_two_invalid_replies_then_ok_make_three_rows_with_raw_replies` |
| 3 | Fallback writes rows for both models; turn is `turn`; second read is `read_second`; gate is `gate` with its `gate_call_id` | `Reads.test_criterion_3_fallback_turn_and_second_read_have_their_own_rows`, `Gate.test_criterion_3_a_gate_dispatch_writes_a_gate_row_linked_to_its_gate_call` |
| 4 | Timeout: `timeout`, no raw reply; HTTP error: `transport_error`, first 300 chars | `Outcomes.test_criterion_4_timeout_has_no_raw_reply_and_an_http_error_keeps_300_chars` |
| 5 | A process killed inside the transport leaves `interrupted` | `Outcomes.test_criterion_5_a_process_killed_in_the_transport_leaves_the_row_interrupted` (`SystemExit`); a real killed child in criterion 22 |
| 6 | Customer list changes the hash; same prompt, same hash | `Outcomes.test_criterion_6_the_prompt_hash_follows_the_filled_in_prompt` |
| 7 | A trace write that raises still completes the read; `read_jobs` and `gate_calls` totals equal an untraced run | `Failures.test_criterion_7_a_trace_write_that_raises_still_completes_the_read_with_the_same_totals` (`ai_calls` dropped), `Gate.test_criterion_7_gate_calls_are_unchanged_when_the_trace_write_fails` |
| 8 | `/ai` section and `/ai/calls/{id}`: admin 200 with the raw reply; boss and employee 403 and no raw reply or section on `/ai`; review-screen link for admins only | `Pages.test_criterion_8_admin_sees_the_list_and_the_raw_reply_others_get_403_and_no_reply`, `..._the_list_filters_by_kind_outcome_and_sheet`, `..._the_review_screen_links_to_the_calls_for_admins_only` (roles: `view_ai_calls` in `hasc/web/roles.py`) Round 2: `Pages.test_criterion_8_a_failed_reads_error_text_reaches_admins_only` (a real failed read with a synthetic customer marker in the reply: admin sees it in `/ai`, `/ai/partial` and `/api/ai/stats`; boss gets 200 without it, only "đọc ảnh không được"); the detail page also shows the trace's `photo_id` next to the sheet link. |
| 9 | Retention blanks `raw_reply` older than 90 days, nothing else | `Retention.test_criterion_9_rows_older_than_90_days_lose_only_their_raw_reply` |
| 22 | Failed prewrite: call still goes out, read completes, one log line; kill after a good prewrite leaves `interrupted` with NULL tokens and cost | `Failures.test_criterion_22_a_failed_prewrite_still_sends_and_logs_one_line_per_call`, `Failures.test_criterion_22_a_call_killed_after_a_good_prewrite_leaves_interrupted_with_null_usage` (a forked child that `_exit`s inside the transport) |
| 23 | HTTP 200 rejected by the reader or gate parser is `invalid_reply`; no message text stores only the allowlisted keys | `Failures.test_criterion_23_an_http_200_the_reader_rejects_is_invalid_reply_not_ok`, `Gate.test_criterion_23_a_gate_reply_the_parser_rejects_is_invalid_reply`, `Failures.test_criterion_23_a_reply_with_no_message_text_keeps_only_the_allowlisted_keys` (echoed-prompt and image markers absent) Round 2: `RoundTwo.test_criterion_23_markers_nested_inside_choices_are_not_stored`, `..._a_reply_the_parser_trips_over_is_invalid_reply` (non-text content, `TypeError` kept as before), `..._an_unrecognised_turn_word_is_invalid_reply_and_keeps_rotation_zero`, `Gate.test_criterion_23_a_gate_reply_that_is_not_text_is_invalid_reply`. |
| 24 | 2,000 eligible rows with a 10 s budget stop cleanly and finish next run; exactly 90 days kept; held write lock waits or stops, never raises | `Retention.test_criterion_24_two_thousand_rows_stop_at_the_budget_and_finish_next_run`, `..._a_row_exactly_90_days_old_is_kept`, `..._a_held_write_lock_stops_the_pass_and_never_raises` Round 2: `RoundTwo.test_criterion_24_a_lock_held_for_most_of_the_budget_is_waited_out_within_it`: retention sets its own 1 s busy wait (restored after), retries a locked batch until the budget is spent, and ends at about budget + one busy wait; tested at a 3 s budget with a lock released at 2.5 s (pass finishes) and at a 1 s budget with a lock never released (ends under 1.5 s, returns False). |

Also: `tests/test_import_boundaries.py::test_traces_imports_no_web_reader_worker_or_db`; `hasc/reader` imports only `hasc.traces`, no `hasc.web`.

## Choices the spec left open

- Kind and links travel in a context variable (`traces.links`), set by the callers (`process_job`, `CloudReader.turn/_read_with`, `read_sheet` for `read_second`, `_dispatch` for `gate`); the transport wrapper reads it. A caller whose parser rejects a 200 calls `traces.reject`, which rewrites that row to `invalid_reply`.
- `attempt` counts per model inside one read, so a fallback restarts at 1. A gate row has no `photo_id` (the photo is linked only after filing); it carries `gate_call_id`.
- The `/ai` section shows to admins only (not bosses): the raw reply and the list share one gate.
- The worker's tracing connection is its own (`get_connection(auto_migrate=False)`), so a trace failure never touches the reader's or the gate's transactions.
- UNPROVEN: the live worker under real SQLite contention, and the DB size after a week (spec test plan).

## Round 2 (verdict `VERDICT-traces-r1.md`)

- A1: `openrouter_status` and `ai_overview` take `full_errors`; only roles in `view_ai_calls` (admin) get the read job's `last_error`, everyone else the fixed label "đọc ảnh không được". Applies to `/ai`, `/ai/partial` and `/api/ai/stats`.
- A2: with no message text, `choices` keeps only `finish_reason` and `index`, and `message` only `role` and `refusal` (`hasc/traces.py` `_choice`).
- A3: any exception from the reader's parser marks the attempt `invalid_reply` and is re-raised unchanged; same for the gate parser; an unrecognised turn word is `invalid_reply` and the rotation stays 0.
- A5: see criterion 24 above.
- A6: `ai_call.html` shows `#photo_id` and the sheet link.

## Known limits

- A4: the `invalid_reply` rewrite happens right after the HTTP reply returns. If the process dies in that instant, the row stays `ok` although the reader rejected the reply (the read is retried or fails on its own). Accepted.
- The read job's `last_error` is still written to `events` ("read_failed" detail) as before; the review history shows only action labels, not that detail. Not changed here.

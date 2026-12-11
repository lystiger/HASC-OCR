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

# PR B: watchdog (spec r2, part B: criteria 10-21 and 25-30)

Branch `feat/watchdog`, stacked on `feat/traces`. Migration `hasc/db/migrations/012_watchdog.sql`; `hasc/watchdog.py` (`python -m hasc.watchdog [--db PATH] run`), `hasc/notify.py`, card `hasc/web/watchdog_status.py` in `ai.html`, task functions in `windows/common.ps1`. Tests are in `tests/test_watchdog.py` (fake probes, clocks and Zalo `call`; no real message); run `PYTHONPATH=. python -m unittest -v tests.test_watchdog`.

| # | Criterion | Proof |
|---|---|---|
| 10 | Each check is `broken` on a breaking fixture and `ok` on a healthy one | `Checks.test_criterion_10_services`, `..._website`, `..._disk`, `..._gate`, `..._bot`, `..._backup`, `..._budget`, `..._reads`, `..._the_sc_query_probe_reads_the_state_number` |
| 11 | A check that raises is `broken` with the error type | `Checks.test_criterion_11_a_check_that_raises_is_broken_with_the_error_type` (the website probe's `OSError`s are a website failure with their own reason, not a check error) |
| 12 | One `❌` on break, nothing while broken, one `✅` | `Messages.test_criterion_12_one_message_per_change`, `..._the_check_results_are_committed_before_any_send` |
| 13 | Reminders every 6 h, skipped 22:00-06:00 | `Messages.test_criterion_13_reminders_every_6_hours_except_at_night` (14:00, 20:00, 08:00, 14:00) Round 2: `RoundTwo.test_criterion_13_a_reminder_that_failed_at_21_45_is_not_retried_at_night`, `..._breaks_and_recoveries_still_send_at_night` |
| 14 | Morning message once; lists broken checks; 11:50 yes, 12:10 no | `Messages.test_criterion_14_the_morning_message_is_sent_once_and_lists_the_broken_checks`, `..._a_first_run_at_11_50_sends_and_at_12_10_does_not` |
| 15 | One row per key; retry rules; never twice | `Sender.test_criterion_15_*` (five tests) Round 2: `RoundTwo.test_criterion_15_a_5xx_answer_to_a_send_is_never_retried` (the real `call`, `urlopen` faked), `..._two_overlapping_drains_try_a_row_once` |
| 16 | No alert chat: states stored, nothing queued or sent | `Messages.test_criterion_16_without_an_alert_chat_states_are_stored_and_nothing_is_queued_or_sent` |
| 17 | No customer, sender or sheet value in any message | `Messages.test_criterion_17_no_message_holds_a_customer_sender_or_sheet_value` (all 8 checks and the morning message) |
| 18 | Task as `hasc`, 15 min, IgnoreNew, 5 min limit, no prompt | `Scripts.test_criterion_18_the_task_runs_as_hasc_every_15_minutes_with_no_prompt` (script text). A one-off `pwsh` run with mocked cmdlets showed those task settings. CI checks added to `windows-bundle.yml`: UNPROVEN until that workflow runs |
| 19 | `/ai` card for admins only; red after 30 min | `Card.test_criterion_19_*` (three tests); viewed at 1440 and 375 px |
| 20 | A run with the website timing out ends under 30 s | `Messages.test_criterion_20_a_full_run_with_a_website_that_never_answers_stays_under_30_seconds` (real probe against a silent local socket; services probe faked) |
| 21 | Suite passes; import boundary | `./scripts/check`; `TestImportBoundaries.test_watchdog_and_notify_do_not_load_web_or_reader` |
| 25 | Gate cap reason; no new message at midnight; recovery only when clear | `Scenarios.test_criterion_25_a_spent_gate_cap_changes_the_reason_without_a_new_message` |
| 26 | Running 31 min broken; failures by Vietnam date; queued 15 min ok | `Scenarios.test_criterion_26_*` (three tests, one in subprocesses under other `TZ`) |
| 27 | Old last poll despite a heartbeat; bad backup status | `Scenarios.test_criterion_27_*` (two tests) Known limit N2: a failed poll answered with HTTP 504 still counts as a successful one |
| 28 | No send starts after 120 s; 25 h alert expires | `Sender.test_criterion_28_*` (two tests) Round 2: `RoundTwo.test_criterion_28_a_claim_that_crosses_120_seconds_does_not_start_the_send`. The 15 s per send is a socket timeout, not a total (known limit) |
| 29 | Window [07:30, 12:00); expiry; clock moved back | `Scenarios.test_criterion_29_*` (three tests) Round 2: `RoundTwo.test_criterion_29_a_queued_morning_row_is_not_sent_after_the_clock_moves_back_to_07_29`, `..._a_claim_that_crosses_noon_does_not_send` |
| 30 | Disable and wait before copying, enable after; failure and repair | `Scripts.test_criterion_30_*` (script text); the mocked `pwsh` run showed `Stop-WatchdogTask` waiting out a run and throwing if it never ends. Real Task Scheduler: UNPROVEN |

R11's once-a-day retention: `Messages.test_r11_old_raw_replies_are_blanked_once_a_vietnam_day` (calls `traces.blank_old_replies`).

## Choices the spec left open

- A PC without `config\zalo.env` has no `hasc-zalo` service: `services` does not expect it and there is no `bot` check. With gating off there is no `gate` check. A check that does not apply has no row.
- `Grant-ServiceQuery` gives `hasc` read access to the four services' state. A task logon is not an interactive or service logon, which Windows' default service permissions name, so `sc query` would be refused. UNPROVEN on Windows.
- The watchdog logs to `logs\watchdog.log` (1 MB, one older file), with one `run: name=state` line per run.
- The task is registered after the services are up, and a failed registration fails the install.
- `budget_status` moved to `hasc/budget.py` and `read_env` to `hasc/envfile.py`, so the watchdog imports neither `hasc.web` nor `hasc.reader`.
- `delete.ps1` stops and removes the task. `-ZaloAlertChatId` sets the ID on a first Zalo setup.

## Known limits

- An update that fails after files were replaced leaves the task disabled, as for the backup task; `fix.cmd` registers it again. No morning message is the phone-side signal.
- Downgrading to a release without the watchdog leaves the task behind; its runs fail and send nothing.
- UNPROVEN, for the live trial: the HTTPS probe under the `hasc` task account, catch-up after a boot, and phone arrival.

## PR B round 2 (verdict `VERDICT-watchdog-r1.md`)

- B1: night hours are checked at send time too. A reminder still unsent at 22:00-06:00 becomes `skipped`; break and recovery messages send at any hour.
- B2: a morning row is sent only inside [07:30, 12:00) of the date in its key, checked again right after the claim; otherwise `expired`.
- B3: `call` raises `ZaloUncertain` for an HTTP 5xx on every method but `getUpdates`. This also changes the daily summary: a 5xx on its send is now `failed` and not retried (before, it retried up to 3 times). Its tests pass unchanged.
- N1: the claim matches the status and the attempt count that were listed, so a row another drain tried meanwhile is left alone.
- N3: the 120 s start deadline is checked again after the claim; a claim past it is undone.
- N5: fixed on the base (`b991ac7`), picked up by rebase.
- `skipped` was added to the status list inside `012_watchdog.sql`, which no release has applied.

Known limits from round 1, not changed:

- N2: `getUpdates` answered with HTTP 408 or 504 looks like an empty poll and refreshes `last_ok_at`, so `bot` can stay green while a gateway fails every poll. Inherited receiver behaviour.
- N3: the 15 s per send is a per-read socket timeout; a reply that trickles can take longer. The task's 5 min limit bounds the run (enforcement on Windows UNPROVEN).
- N4: whether Task Scheduler still reports `Running` for an active instance after the task is disabled is UNPROVEN. Live-trial item on Windows.

# PR: bot replies (012)

Branch `feat/bot-replies`, spec `bot-replies-spec.md` r4 (criteria 1-15, slices 1-3). Migration `hasc/db/migrations/013_bot_replies.sql` (rebuilds `zalo_inbox`: `receipt_key`, status `other_sheet`; the runner in `hasc/db/migrations.py` runs a file that starts with `-- foreign_keys: off` with foreign keys off and runs `PRAGMA foreign_key_check` before the commit). Reply code: `hasc/zalo/replies.py` (texts, keys, eligibility, windows, drain); outbox: `hasc/notify.py` (`send_due` takes `scope`, `retry`, `max_attempts`, `recover_after`, `judge`); receiver: `hasc/zalo/receiver.py`, `hasc/zalo/__main__.py`; join: `hasc/zalo/join.py`; B8 and `other_sheet`: `hasc/intake.py`, `hasc/worker/gate.py`; P62: `hasc/rules/rules.py`.

Every test uses a file-backed database, a fake clock (`tests/replies_kit.py`) and a fake Zalo server (`FakeZalo`); no network, no paid call, no real message. The fake gate and reader replies are strings through `FakeTransport` and `FakeReader`. Run: `PYTHON=.venv/bin/python ./scripts/check`.

| # | Criterion | Test (path :: name) | Result |
|---|---|---|---|
| 1 | Window: 1 photo, 3 photos, exactly 30 s joins, 30.001 s splits, every 20 s with the 120 s cap, delayed batch, two chats, redelivery | `tests/test_bot_replies_receipt.py` `TestCriterion1Window::test_criterion_01_*` (10 tests) | pass |
| 2 | Count: filed and not_form count; failed and rejected do not and get C4; only-failed window has no receipt | `TestCriterion2Count::test_criterion_02_*` (2) | pass |
| 3 | Duplicates: 2 new + 2 repeats, only repeats, other-chat bytes, redelivery, pre-upgrade fixture after the migration | `TestCriterion3Duplicates::test_criterion_03_*` (6; the fixture builds a database at migration 012 and upgrades it) | pass |
| 4 | Atomic queueing: kill before the window closes, kill inside the window commit, C4 in the same commit for all four transitions, B8 in the settle commit | `TestCriterion4Atomic::test_criterion_04_*` (5); `tests/test_bot_replies_gate.py` `TestCriterion5NotForm::test_criterion_05_the_b8_row_is_in_the_same_commit_as_the_settle`, `::test_criterion_04_every_not_form_settle_has_its_b8_row_in_the_same_commit` | pass |
| 5 | B8: once, after the receipt, never before; none for a group photo or a pre-release row; expires after 2 h, counted from queueing: the `not_form` settle and its B8 are stamped with the clock once the gate reply is back, not the batch start or the dispatch (TEST F05, r2: a settle 119 min into a batch, and a gate reply that takes 45 s, still give 2 h from queueing) | `tests/test_bot_replies_gate.py` `TestCriterion5NotForm::test_criterion_05_*` (10, with `test_criterion_05_f05_a_b8_settled_119_minutes_into_a_batch_has_its_full_2_hours` and `test_criterion_05_f05_a_b8_expires_2_hours_after_it_was_queued_when_the_gate_reply_is_slow`) | pass |
| 6 | Welcome: text and photo, with and without a name, once and never again, not when joining is off or for known senders, right code gives the confirm only, skipped when the sender joins first | `tests/test_bot_replies_onboarding.py` `TestCriterion6Welcome::test_criterion_06_*` (7), `TestCriterion6SwitchOff` (1) | pass |
| 7 | Confirm: new text with and without a name, to `chat.id` or the sender, kill before the claim sends once, kill after the claim ends failed, revoked first is skipped | `TestCriterion7Confirm::test_criterion_07_*` (6) | pass |
| 8 | Revoked: right code gives `revoked` before the limiter, nothing written, env-listed sender still stored, admin reactivation works; the rejoin and reply-target tests now expect the new behavior | `tests/test_zalo_qr_join.py` `test_criterion_08_revoked_sender_with_the_right_code_stays_revoked_and_nothing_is_written`, `test_criterion_08_env_listed_sender_revoked_in_the_database_still_has_photos_stored`, `test_criterion_03_admin_revoke_and_restore_and_rejoin`, `test_join_reply_target_and_malformed_events`; `tests/test_bot_replies_onboarding.py` `TestCriterion8Revoked` | pass |
| 9 | Crash and retry: kill after queue, after claim, before the call, after Zalo accepted; exception while running; `ZaloError` retried once at 1 min, `ZaloUncertain` not (TEST F02: a 200 whose JSON is not an object, or has no `ok`, on a `sendMessage` is `ZaloUncertain`: one attempt, never retried; `ok: false` is still retried. The rule is in the shared `call`, so it covers `sendMessage` only: watchdog alerts and daily summaries also send with it and no longer retry an odd 200, by decision; every other method, `getWebhookInfo` and `getUpdates` included, behaves as before, so a 200 `{"error_code":404}` on `getWebhookInfo` is still no webhook, TEST R2-01); 2 h expiry; 02:00 sends; mid-window restart | `tests/test_bot_replies_onboarding.py` `TestCriterion9CrashAndRetry::test_criterion_09_*` (13, with `test_criterion_09_f02_*` x3 and `test_criterion_09_r2_01_getwebhookinfo_with_an_odd_200_is_still_no_webhook` through the real `call` and a fake HTTP server); `tests/test_bot_replies_receipt.py` `TestCriterion9MidWindowRestart` | pass |
| 10 | Ownership: two connections and a barrier inside the fake send, both directions | `tests/test_bot_replies_receipt.py` `TestCriterion10Ownership::test_criterion_10_*` (2, real threads) | pass |
| 11 | Switch: `0`/unset, `staging` with mixed private and group traffic, `1`, restart under `0`, sender removed from the staging list, B8 queued by the worker under `0` | `tests/test_bot_replies_receipt.py` `TestCriterion11Switch::test_criterion_11_*` (7); `tests/test_bot_replies_gate.py` `test_criterion_11_*` (2) | pass |
| 12 | Date hint: prompt holds the hint; a rev 3 sheet (day 3, month 12) through the real gate filing and a fake read shows 03/12/2026 on the office page and `Ngày: 3 Tháng: 12` in the export, no mark; an unreadable date keeps the mark | `tests/test_bot_replies_gate.py` `TestCriterion12DateHint::test_criterion_12_*` (3). Live rev 3 accuracy: **UNPROVEN** | pass (fake part) |
| 13 | P62: no flag on a net mismatch, thickness rule still flags, old stored flag and office edit survive the upgrade with the export unchanged | `tests/test_rules.py` `test_criterion_13_*` (2), `tests/test_reading.py` `test_criterion_13_a_net_weight_mismatch_neither_flags_nor_rereads`, `tests/test_worker.py` `test_criterion_13_a_fresh_read_adds_no_net_flag_on_either_side`, `tests/test_bot_replies_gate.py` `TestCriterion13P62Upgrade` | pass |
| 14 | Global: the full suite and the scorer tests pass | `PYTHON=.venv/bin/python ./scripts/check` | `./scripts/check`: import boundaries 5 OK, full suite "Ran 845 tests ... OK", scorer tests "Ran 22 tests ... OK", "All checks passed successfully." |
| 15 | Other sheets: `parse_gate` accepts `daily` and `pellet`; both settle as `other_sheet` (staging: `staging_checked`) with reason, no sheet, no read job, no B8; they count in the receipt; a byte resend is a `duplicate`; a back after a daily does not pair to it; a `daily` or `pellet` keeps the date the gate gave, also outside the 7-day filing lookback and in the gate's own year (TEST F07; a blower sheet is filed as before) | `tests/test_bot_replies_gate.py` `TestCriterion15OtherSheets::test_criterion_15_*` (10, with `test_criterion_15_f07_*` x5). Real-gate run on the 14 + 2 + 10 real photos: **TEST** (not run here) | pass (fake part) |
| E2E 1 | New worker: photo first (welcome, not stored), wrong code, right code (confirm); each once; a restart sends nothing new; revoked sender with the right code gets nothing | `tests/test_bot_replies_onboarding.py::TestSlice1EndToEnd::test_e2e_slice_1_new_worker_gets_welcome_then_confirm_once_each` (real receiver loop via `python -m hasc.zalo --once`) | pass |
| E2E 2 | 3 photos 10 s apart, 1 same-chat resend, 1 failing URL: one "Đã nhận 3 ảnh ✓", one B9, one C4; a restart mid-window queues the receipt once; switch `0` skips a queued one | `tests/test_bot_replies_receipt.py::TestSlice2EndToEnd::test_e2e_slice_2_*` (2) | pass |
| E2E 3 | A selfie, a báo cáo ngày and a rev 3 sheet through the receiver, the worker gate (fake gate replies) and the fake reader: one receipt for all three, B8 after the receipt for the selfie only, the báo cáo ngày kept as `other_sheet`, the office page shows 03/12/2026, no P62 flag | `tests/test_bot_replies_gate.py::TestSlice3EndToEnd::test_e2e_slice_3_selfie_daily_and_rev_3_sheet` (real receiver loop and `run_gate_batch`) | pass |

Also: `tests/test_import_boundaries.py` passes (`hasc/notify.py` still does not load `hasc.web` or `hasc.reader`; `receiver.py` and `join.py` import `hasc.zalo.replies` only inside functions).

## Known limits (TEST r1)

Round 1 verdict FAIL; F02, F05 and F07 are fixed above, with the two TEST r2 corrections (R2-01, F05). These stay as they are, by decision:

- F01: an admin revoke that commits in the milliseconds between the last eligibility check and `sendMessage` still lets that one confirm go out.
- F04: a definitive refusal that takes long to come back is retried one minute after the claim, not one minute after the failure.
- F06: at exactly photo time + 30 s, a close pass that runs first sends the old receipt and a photo with that same timestamp starts a new window.
- F08: the migration 013 rebuild of `zalo_inbox` drops a custom trigger on that table; the stock schema has none.
- F09: a receiver that starts fails a stranded `sending` claim at once, while a running one waits for the 5-minute threshold; both end the row terminal.

## UNPROVEN (live items)

- Phone arrival of each text, and the look of the Vietnamese texts on a real Zalo client.
- The staging trial (`HASC_BOT_REPLIES=staging` on the office PC with the staging sender).
- Rev 3 date accuracy of the gate with the new hint: check the "cần kiểm tra ngày/ca" count in Hồ sơ and `ai_calls` in the first week after rollout.
- Recognition of `daily` and `pellet` on real photos (criterion 15, TEST): one run of the real gate on the 14 báo cáo ngày, the 2 báo cáo hạt and 10 blower photos, results and cost to be added here.
- Zalo-side retention of unsent messages (C2, C3), and Zalo's behavior when a worker blocks the bot.
- The migration on the office PC's real database (tested on a made-up 012 database with gate and trace rows).

## Choices the spec left open

- Same-chat duplicate (R3) is decided in SQL by an earlier row with the same chat and `sha256`, whatever its status, so `deliver`'s own lookup (one status list) and R3 may differ only for a status outside that list.
- A window whose receipt is not allowed at queue time (switch `0`, sender not eligible) is still closed and its rows get `receipt_key`, with nothing queued. Otherwise switching replies on later would send receipts for old photos.
- The first drain after a receiver start fails every `sending` reply at once; later drains use the 5 minute rule. The spec's criterion 7 wants "failed at the next drain" after a kill, and a new process has no send in flight.
- Window closing uses `now - last >= 30 s` or `now - first >= 120 s` (R2 "30 s have passed"). A photo that arrives exactly at +30 s but after the close pass starts a new window.
- B8 for a photo whose window had no receipt row (replies were off then) is not held for a receipt.
- An invalid or unknown `HASC_BOT_REPLIES` value means `0`.
- The welcome and join confirm recipient is `chat.id`, or the sender ID when missing; welcome keys use the sender ID, confirm keys `sender:message_id`; IDs hold no `:`.
- `try_join` and `store_event` no longer take `call` and `token`: nothing sends from them.
- The installer writes `HASC_BOT_REPLIES=staging` into a new `zalo.env`; an existing file is not touched (it stays at `0` until the line is added by hand).

## Spike: Zalo file event shape (run B)

On 2026-12-11 the office receiver logged `Ignored: message.file.received in PRIVATE chat …`. File messages arrive through `getUpdates`, but their fields are unknown, and run B (a KHSX `.xlsx` sent to the bot) needs them. `hasc/zalo/receiver.py` now logs what is needed to decide, and keeps nothing.

- Every event that is not `message.image.received` or `message.text.received` prints `Shape: <event_name>: <key paths with types>` after its `Ignored:` line. Paths are sorted, lists show `[]` and the shape of their first item, values are never printed.
- A `message.file.received` event from an allowed source tries one download of the first non-empty string under a key containing `url` inside `message`, and prints `Spike download: status=<ok|error type> bytes=<n> magic=<first 4 bytes hex> after=<seconds since the message date>`, or `Spike download: no url key`. The URL, file name and content are never printed, nothing goes to disk or the database, and an exception prints its type only.
- File events still count in `ignored_events` and queue no reply.
- Tests: `tests/test_zalo_file_spike.py` (12, made-up events and a fake fetch).
- **UNPROVEN (live):** the real field names, whether the URL downloads, the size and type. Read them from the receiver log after one `.xlsx` is sent to the bot, then remove or keep the spike by decision.

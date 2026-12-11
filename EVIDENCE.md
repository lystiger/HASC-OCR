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

# PR: KHSX import (013 run A)

Branch `feat/khsx-import`, spec `khsx-import-spec.md` r3 (R1-R12, criteria 1-15). Migration `hasc/db/migrations/014_plan_import.sql`; `hasc/plan_import.py` (pure parse and check, plus `python -m hasc.plan_import --report`), `hasc/plan_store.py` (store, import, folder back-fill, withdraw, restore, retry), `hasc/plan_targets.py` (Keep and correct, `current_plan_line`), `hasc/web/plans_page.py` with `plans.html` and `plan_detail.html`; the worker loop is now `Loop.step` in `hasc/worker/__main__.py`. Tests use made-up plans built in code (`tests/plan_kit.py`), a file-backed database, a fake clock and a reader that fails on any use: no network, no AI call. Run `PYTHONPATH=. python -m unittest -v tests.test_plan_import tests.test_plan_store tests.test_plan_page tests.test_migration_014`.

| # | Criterion | Proof (test path, result) |
|---|---|---|
| 1 | Migration 014 on an empty DB and on 001-013 with rows in every table | `tests/test_migration_014.py` `Migration014.test_criterion_1_*` (4 tests; the second inserts one row into each of the 20 older tables, checks them unchanged, `foreign_key_check` empty). Pass |
| 2 | Built two-page PDFs: numbers exact with page and position; `1.200`, `3686,67`, `3.686,67`; Song Sao by content; bag; three thicknesses (rule 3); seven numbers (rule 2, no guess); no machine token is skipped | `tests/test_plan_import.py` `Pdf.test_criterion_2_*`, `SongSao.test_criterion_2_*`, `PlanTime.test_criterion_2_*` (23 tests, through real generated PDFs read by pypdf in layout mode); the TEST r1 fixes F03, F05 and F10 are in `StandardColumnArea` and `SongSaoBlankCells` (see below). Pass |
| 3 | Each R7 rule at its inclusive bounds; rule 3 over 2; rule 5 over 6; Song Sao skips the metres part | `tests/test_plan_import.py` `Rules.test_criterion_3_*` (19 tests: 0.97/1.03, -1/+25 m, 0.95/1.05 for 2x, 5/300 mic, 50/3000 mm, 3%). Rule 5 over 6 cannot both fit inside the 5..300 mic range, so that test widens `Limits.thickness_range` (the constants sit in one `Limits` block). Pass |
| 4 | Host run on the six real PDFs through the worker, counts and pages only | **HOST** (orchestrator). Command: `python -m hasc.plan_import --report <pdf>...` prints per file: layouts, rule counts 1-9 and Tổng KL lệch, plan time and source, seconds, the pages of every rule-2 and rule-3 line. For the worker path and import seconds in `plan_files`, import them on a scratch DB through the website or `HASC_PLAN_DIR`. Not run here (no real PDFs in the sandbox) |
| 5 | Upload by HTTP then worker loop: one row, lines, `imported`; same bytes refused with the link; corrupt PDF `failed`, no lines; Thử lại then the next loop | `tests/test_plan_page.py` `UploadAndWorker.test_criterion_5_*` (4 tests, plus `test_f06_*`; the last makes the first attempt fail with a faked `OSError`, retries, and the next loop imports it). Pass |
| 6 | Crash safety | `tests/test_plan_store.py` `CrashSafety.test_criterion_6_*` (4 tests: exception after 3 of 6 lines inserted leaves none and `failed`; `importing` at worker start (through `main`) returns to `received` and is imported once, also on a second start; a withdrawal made on a second connection during the parse leaves it `withdrawn` with no lines and a restore re-imports; a failure after a withdrawal stays withdrawn). Pass |
| 7 | Folder back-fill | `tests/test_plan_store.py` `FolderBackfill.test_criterion_7_*` (7 tests; TEST r1 F04, F07 and F11 add `test_f04_*`, `test_f07_*`, `test_f11_*`: stable file stored on the second scan; size change waits for two agreeing scans; same bytes as a web upload give one row; folder bytes and mtime unchanged; unset folder logs once through `main`). Pass |
| 8 | Machine lookup unchanged | `tests/test_plan_store.py` `MachineLookup.test_criterion_8_*` (imports in all five statuses leave `machine_for` equal for four keys, one of them only in an import; `hasc/plans.py` imports no `plan_*` or `hasc.db`). `tests/test_plans.py` and `tests/test_row_machines.py` are unchanged and pass. Pass |
| 9 | Worker order | `tests/test_plan_store.py` `WorkerOrder.test_criterion_9_*` (TEST r1 F01 adds `test_f01_*`; one received plan and three reads: the plan is `imported` before the first read; two received plans: one per loop; gate, scan, import, reads in that order, recorded; gate not repeated when not due). Pass |
| 10 | Roles and upload limits | `tests/test_plan_page.py` `Roles.test_criterion_10_*` (8 tests: operator 403 on page, detail, upload, keep, correct, retry, restore, withdraw and nothing changed; employee and boss 200/303 except restore 403; admin all; non-`%PDF-` named .pdf, a PDF named .bin, no extension, cap + 1 (413) refused; exactly `MAX_FILE_SIZE` accepted, `EXACT.PDF` in capitals). Pass |
| 11 | Keep and correct | `tests/test_plan_page.py` `KeepAndCorrect.test_criterion_11_*` (10 tests, plus `test_f08_*`: one edit with user, time, old target and `version` + 1; a stale version from a second session refused with "Dòng này vừa được sửa, hãy tải lại" and nothing changed; Keep refused on rules 2, 3, 4 and allowed on 6-9; `0`, `-1`, `abc`, `inf`, `nan`, `10001` and seven more refused; `13,5` stored as 13.5; Keep after a correction returns the printed target). Pass |
| 12 | `current_plan_line` | `tests/test_plan_store.py` `CurrentLineCases.test_criterion_12_*` (12 tests, plus `test_f02_*` and `test_f09_*` from TEST r1: newest plan time, later received on a tie, older-only keys, withdrawn ignored, plan time at or after `at` ignored, conflict versus equal targets, open `ask` target none, aliases from the names file, null customer or number, plan-time source header, file name, received). Pass |
| 13 | No AI call in import or check | `tests/test_plan_store.py` `WorkerOrder.test_criterion_13_the_import_and_the_check_make_no_ai_call`; also the two end-to-end tests run the worker with `NoReader` and assert `ai_calls` empty. Pass |
| 14 | Browser walkthrough, 1280 px and 390 px | `python scripts/khsx_walkthrough.py` builds made-up data through the real import code (38-line plan with all rule kinds, one Keep, one correction, a withdrawn plan, a failed file, a waiting file), serves the site and screenshots with Playwright Chromium. Seen and fixed: the 390 px list hid status and buttons behind a sideways scroll (now one card per import), and the all-lines table wrapped customer names into tall rows (now one line, scrolls sideways). Data test: `Pages.test_criterion_14_data_a_withdrawn_import_is_greyed_with_khôi_phục_for_admin_only`. Images: list [1280](evidence/khsx-import/list-1280.png), [390](evidence/khsx-import/list-390.png); detail with open lines first, a Keep and a correction as handled [1280](evidence/khsx-import/detail-1280.png), [390](evidence/khsx-import/detail-390.png); admin list [1280](evidence/khsx-import/list-admin-1280.png), [390](evidence/khsx-import/list-admin-390.png); withdrawn import greyed with Khôi phục [1280](evidence/khsx-import/detail-withdrawn-admin-1280.png), [390](evidence/khsx-import/detail-withdrawn-admin-390.png); a failed file with the Vietnamese message and Thử lại (TEST r1 F06, list shots re-taken): detail [1280](evidence/khsx-import/detail-failed-1280.png), [390](evidence/khsx-import/detail-failed-390.png). The nav item "Kế hoạch" is in each screenshot. Pass |
| 15 | `./scripts/check` | Sandbox: `./scripts/check` ended `==> All checks passed successfully.` (import boundaries 6 tests OK; full suite `Ran 968 tests in 651.641s` OK; scorer `Ran 22 tests` OK). Host: **HOST** (orchestrator) |
| E2E 1 | Slice 1: component proof only | `Pdf` and `Rules` classes in `tests/test_plan_import.py` (real generated PDF, pypdf, parse, check). Pass |
| E2E 2 | Slice 2: a stored `received` row and a folder file through the real worker loop to `plan_lines` | `tests/test_plan_store.py` `EndToEnd.test_slice_2_a_stored_row_and_a_folder_file_go_through_the_real_worker_loop_to_plan_lines` (`main` with a fake clock and sleep, `HASC_PLAN_DIR` from the worker env file). Pass |
| E2E 3 | Slice 3: HTTP upload by an office account, worker loop, detail page, Keep, correct, withdraw, admin restore | `tests/test_plan_page.py` `EndToEnd.test_slice_3_an_office_account_uploads_the_worker_imports_and_the_page_clears_what_needs_a_look` (FastAPI test client, `Loop.step`). Pass |

R12: `tests/test_import_boundaries.py::test_plan_import_imports_no_web_reader_db_or_worker` (imports and a fresh interpreter). Pass.

## TEST r1 fix round 1 (013 run A)

TEST gave FAIL on `0090e4a`. F12 and F13 are deferred by Lystiger; the rest are fixed in one commit. Run `PYTHONPATH=. python -m unittest tests.test_plan_import tests.test_plan_store tests.test_plan_page`.

| Finding | Fix | Proof (test names start `test_fNN_`) |
|---|---|---|
| F01 | `Loop.step` runs the plan import in its own handler: the error is printed (the type and the plan file id only, TEST r2 N03), `importing` goes back to `received`, and the read drain still runs; the next loop retries | `WorkerOrder.test_f01_*` (3: trigger fault on the claim, a failing status write after a parse error, nothing else to do) |
| F02 | `stamp` keeps microseconds, so `received_at`, the derived plan time and the `current_plan_line` comparisons keep them | `CurrentLineCases.test_f02_*` (2: A at +0.100 s, B at +0.900 s, lookup at +0.500 s returns A) |
| F03 | The numeric run is the one right after the core word and ends at the first non-number; a core word or numbers in the Note never form it; blank real cells give rule 2. Superseded by TEST r2 F03 below: on a page with a header the run is found by column position | `StandardColumnArea.test_f03_*` (7, incl. the verdict's note-substitution case: rule 2, no target on the note's key) |
| F04 | `FolderScan` forgets a path absent from a scan | `FolderBackfill.test_f04_*` (2) |
| F07 | stat before and after the read (size, mtime, inode); a difference stores nothing that scan | `FolderBackfill.test_f07_*` (3: size change mid-read, same size and mtime with another inode, a file that vanishes) |
| F09 | `customer_key` is the name as written, folded; `current_plan_line` expands the looked-up customer to every spelling the current map treats as the same customer | `CurrentLineCases.test_f09_*` (3: alias added after import, alias removed, map read at lookup time) |
| F11 | Scan errors log the exception type only; the host `--report` CLI keeps the basename | `FolderBackfill.test_f11_*` (log of a store and of a scan error holds no name or folder) |
| F05 | Song Sao numbers read from the end, Ống optional, two or three leading numbers handled | `SongSaoBlankCells.test_f05_*` (6: the two masked rows, Ống present, one Set Dao column, wrong counts, no-number continuation) |
| F06 | The list and the detail show "Không đọc được tệp PDF (tệp hỏng hoặc không phải KHSX)"; the raw error stays in `plan_files.error` | `UploadAndWorker.test_f06_*`; shots `list-*`, `detail-failed-*` |
| F08 | `plan_targets` refuses Keep and correct on a withdrawn file (409); restore unfreezes | `KeepAndCorrect.test_f08_*` (2) |
| F10 | `KG_IN_NOTE` does not match a number whose token starts with a minus sign or is part of a longer number | `StandardColumnArea.test_f10_*` (2) |

### Known limits (TEST r1)

- F12: a standard line whose numeric run has the wrong count stores no number at all, so the fields a fixed-column export would identify (for example the 51 host rule-2 rows) reach the reviewer only as raw text. The test at `tests/test_plan_import.py` for seven numbers pins that.
- Song Sao rows with a value after Tổng KL (the Corona column, e.g. `... 82,0 164,1 72 -`): closed by TEST r2 N01 below (one trailing number is dropped when Tổng KL fails the cross-check).
- N02: rows written before a3583a3 keep the alias-canonical key; none exist outside dev.
- F13: a filename-only plan time counts from 23:59 Vietnam time, so such a plan is not eligible for lookups on its own day, and a file named `dd.mm` with no year takes the year it was received, so a December file uploaded in January gets the new year. R3 leaves the time of day open.

## TEST r2 fix round 3 (013 run A)

TEST gave FAIL on `4237e73`: F03 still open, N01 to N06 new. N02 is void (no row written before a3583a3 exists outside dev; see Known limits (TEST r1)). Run `PYTHONPATH=. python -m unittest tests.test_plan_import tests.test_plan_store tests.test_plan_page`.

| Finding | Fix | Proof |
|---|---|---|
| F03 | On a page whose header (the lines before the first machine line) holds `Dày` and `Rộng`, a standard line's run is the numbers that start within `COLUMN_TOLERANCE` (8 characters) of `Dày`'s character offset, right after a core word. A core word or numbers anywhere else (product, note) never form it; no number under `Dày` is rule 2. A page with no such header (continuation page) keeps the run right after the core word, and the line is rule 2 when another core word with a number after it stands later on the line. `extract_pages` applies NFC word by word and keeps every word at its layout column (a decomposed accent is an extra character in layout text, so plain NFC would move the later words of a row left). The generated test PDFs now draw each cell at its column's x in its own text object, header above, numbers under it | `DayColumn.test_r2_f03_*` (9: `CT201 giấy` in the note with blank and with real cells, a note starting with a core word with blank and with real cells, blank Dày, a number in the product name, left/centre/right alignment, accents stored as separate characters, a header without Dày and Rộng), `ContinuationPage.test_r2_f03_*` (3). The F03 adjacent-core and note-substitution tests still pass |
| N01 | A Song Sao row is read only when Tổng KL is KL/1 cuộn x Chạy số cuộn within 1%; if not, one trailing number (a Corona value) is dropped and it is tested once more; then nothing is read (rule 2). Real rows pass (62,6 x 4 = 250,4 against 250,5) | `SongSaoTotalCrossCheck.test_n01_*` (4: the verdict's `200 100 110 90 1 1000 1000 19,5 18,5 72`, a valid row ending `2 82,0 164,1 72`, the 1% bound, a row that fits neither reading) |
| N03 | The import error handler prints the exception type and the plan file id (`Plan import failed: OSError (plan file 3)`), never the message | `WorkerOrder.test_n03_*` (path-bearing `OSError`), `test_f01_*` updated |
| N04 | `FolderScan.run` forgets every observation when the folder is unset, missing or cannot be listed (an unreadable folder still raises) | `FolderBackfill.test_n04_*` (2: folder renamed away for one scan, PDF changed in place with the same size, mtime and inode, stored after two stable scans; listing refused) |
| N06 | When the failed-status write and the reset both raise, the `Loop` remembers it and resets every `importing` file before the next claim (the worker imports one file at a time, so none is in flight at the start of a step) | `WorkerOrder.test_n06_*` (2: one trigger blocking both writes then dropped; a withdrawn file is left alone) |
| N05 | The note weight must be a standalone token: no letter, digit, underscore, dot, comma or minus directly before it (`X13,5 kg` is a code) | `StandardColumnArea.test_f10_only_a_whole_number_token_matches` (four more notes) |

`COLUMN_TOLERANCE` is 8 characters. Measured on generated pages with the header cell "Dày mic" (7 characters): a number left-aligned starts at `Dày`, centred 1 to 4 characters right, right-aligned 3 (`1.200`) to 8 (one digit; two digits 7) characters right; three thicknesses centred or right-aligned start up to 1 left. The next column, Rộng, starts 15 characters on, so a blank Dày never lets Rộng's number stand in for it. The real export is proven by the host run (see UNPROVEN below).

### Known limits (TEST r2)

- On a continuation page (no header), a note that repeats a code and a core word (`... CT201 giấy 30 900 ...`) after blank number cells cannot be told from a product name with a core word before the real core, which must keep working, so such a line can still be read from the note. Pages with a header are exact.
- The header offset is the first `Dày` among the lines before the page's first machine line, and only when `Rộng` is there too; a page whose header comes after its first machine line is read as a continuation page.

## UI work (ui-work skill)

- `ui-ux-pro-max` ran; it recommends Swiss-style minimalism for a table-heavy office tool, which is what the office pages already are. Its palette and fonts were not adopted: the brief says no new design system, so the page reuses `office_base.html`, `.card`, `.badge`, `.btn`, `.table-wrap` and the existing tokens, with about 100 lines of CSS added at the end of `app.css`.
- `~/Projects/agent-stack/LysOmarchy/design/taste.md` does not exist in this sandbox: the direction is UNPROVEN against Lystiger's taste file.

## Choices the spec left open

- `INSERT ... ON CONFLICT (sha256) DO NOTHING` instead of `INSERT OR IGNORE`: OR IGNORE would also swallow a CHECK failure.
- User references in the three tables are `ON DELETE SET NULL`, as in the other tables.
- Layout is decided per page: a page whose lines before the first machine line hold Xẻ, Set and Dao is Song Sao, else standard. A Song Sao page with no header is read as standard and its lines become `unparsed`. Song Sao numbers are read from the end (TEST r1 F05): the last five are Số cuộn/1, Chạy số mét, Chạy số cuộn, KL/1 cuộn and Tổng KL; before the Set Dao values (as many as `Set` words in the header, at least 1) come Dày, Ống, Rộng, Xẻ nắp (4), or Dày, Rộng, Xẻ nắp (3, Ống blank), or Rộng, Xẻ nắp (2, Dày and Ống blank, so rule 2); any other count leaves Dày and Rộng out (rule 2) and keeps the trailing five. The trailing five must pass Tổng KL = KL/1 cuộn x Chạy số cuộn within 1% (one trailing number dropped once, for a Corona value); if not, no number is kept (TEST r2 N01).
- Standard number run: with a `Dày`/`Rộng` header on the page, the numbers that start under `Dày` (within 8 characters) right after the core word, up to the first token that is not a number (TEST r2 F03). Without a header, the numbers right after the core word; the core word is the first one after the order date, preferring one right after the product code, and the last of core words standing next to each other (TEST r1 F03). A number directly followed by a word starting `kg` belongs to the note, so rule 7 can see `13,5 kg`. Any other number after Tổng KL is a ninth column (rule 2).
- A standard line with fewer, more, or unmatched numbers stores no number at all (texts and values empty); the raw line text is kept. A Song Sao line keeps every clear field (see TEST r1 F05). Customer, date, core word and note are still stored.
- Product and code on standard lines: the code is the last word before the core word that mixes letters and digits; the rest is the product. Song Sao: product is what lies between the order date (or machine) and the `CT`/`TĐ-` word, which is the code. A customer is only read when an order-date token follows it.
- A file-name plan time counts from 23:59 Vietnam time of that day, as `plans.py` does; the year is the year of the received time (Vietnam).
- In rule 7 the note's number accepts a dot or a comma as decimal mark (a note is free text); R6's number rule is unchanged for columns.
- Keep and correct are refused on a line of a withdrawn import (409, "Tệp này đã được gỡ nên chưa sửa được dòng. Hãy khôi phục tệp trước."), also from a form loaded before the withdrawal; a restore unfreezes them (TEST r1 F08). Otherwise the route checks `ask` and the version, as "at any time" says.
- `--once` now repeats the loop until a loop does nothing (it used to run one loop), so every received plan is imported at one plan per loop.
- Vietnamese texts the spec did not give, written by DEV: upload refusals ("Chưa chọn tệp PDF.", "Tên tệp phải có đuôi .pdf.", "Tệp này không phải PDF.", "Tệp quá lớn (tối đa 20 MB)."), edit refusals ("Dòng này không cần xem lại.", "Số in của dòng này chưa đọc rõ, hãy nhập số đúng.", "Số không hợp lệ: nhập số lớn hơn 0 và không quá 10000."), status labels, the withdrawn banner, the upload success note and the page's column and count labels.
- `hasc/web/accounts.py` `USER_REFERENCES` gains `plan_files.uploaded_by`, `plan_files.withdrawn_by` and `plan_line_edits.user_id`: an account that uploaded, withdrew or edited a plan counts as used and cannot be deleted (a guard test in `tests/test_account_pages.py` failed until it was added; `Pages.test_an_account_named_by_an_import_or_an_edit_counts_as_used_so_it_cannot_be_deleted`).
- Existing tests that listed the exact migrations applied (`test_bot_replies_gate`, `test_bot_replies_receipt`, `test_zalo_qr_join`) now also expect `014_plan_import.sql`, as #67 did for 013. `tests/test_plans.py` and `tests/test_row_machines.py` are untouched.

## UNPROVEN

- Real KHSX PDFs, PROVEN by the orchestrator's host `--report` on the six real files (fix round 4). The first host run sent every standard line on a header page to rule 2 (19.10 11/11, 27.10 6/6, 29.10 8/8, 14.10 8, 12.11 p.1 6), because `_day_column` took the first word starting `dày`, which stood in another header line at offset 144. The real column header line holds `Dày` at 88 and `Rộng` at 96, and the numbers under it start at 88-89, so the 8-character `COLUMN_TOLERANCE` holds. With the anchor taken from the `Dày` on the line that also holds `Rộng`, the host counts were: 12.11 rule 5 1015, rule 3 24; 14.10 rule 5 11, rule 6 1; 19.10 rule 5 10, rule 6 1; 27.10 rule 5 6; 29.10 rule 5 8; Song Sao rule 5 6, rule 2 7. Test: `DayColumn.test_r4_f03_criterion_2_a_title_line_with_a_dày_word_above_the_column_header_does_not_set_the_anchor`.
- Import time and memory of the 198-page 12.11 on the office PC (criterion 4 and the first live upload).
- Alias consistency after a names-file change (F09) is covered by tests with an injected map and with the env file; the live names file of the office PC is not read here.

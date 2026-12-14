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

# PR: KHSX import (013 run A2, workbook)

Branch `feat/khsx-import`, spec `khsx-import-spec.md` r4 (the "r4 changes" section supersedes r3: the source is the `.xlsx` workbook, not the PDF). Migration `hasc/db/migrations/014_plan_import.sql` (edited in place, never shipped: `sheet`, `row`, `kl_formula`, plan-time sources `saved` and `received`; the layouts `bag` and `unparsed`, the check status `none`, the columns `pages`, `raw_text`, `lines_bag`, `lines_unparsed`, `lines_none` and rule 3 are gone); `hasc/plan_import.py` (pure read and check with `openpyxl`, plus `python -m hasc.plan_import --report FILE.xlsx ...`), `hasc/plan_store.py` (store, import, `*.xlsx` back-fill that skips `~$` lock files, withdraw, restore, retry), `hasc/plan_targets.py` (Keep and correct, `current_plan_line`), `hasc/web/plans_page.py` with `plans.html` and `plan_detail.html`. `hasc/plans.py`, `hasc/zalo/`, `zalo_senders` and the outbox are untouched; `hasc/plans.py` still reads PDFs from `HASC_PLAN_DIR` for machine lookup.

Tests use made-up workbooks that `tests/plan_kit.py` generates: the header on row 11 with line-broken texts (`'Dày\nmic'`, `'Số Cuộn/1 lươt'`), columns A to P as in the real month sheet, formulas in `Chạy số mét`, `KL/cuộn` and `Tổng KL`, an older month sheet and an archive sheet that must never be read, and a `khsx song sao` sheet with the unlabelled width column right of `Ống Rộng`. **openpyxl cannot write the value Excel saves beside a formula**, so the kit writes the workbook with openpyxl and then puts each formula's cached value (`<v>`) and `docProps/core.xml` `dcterms:modified` into the saved zip itself. A `Formula` given no cached value stays unsaved, as in a file no Excel has calculated. No network, no AI call. Run `PYTHONPATH=. python -m unittest -v tests.test_plan_import tests.test_plan_store tests.test_plan_page tests.test_migration_014`.

| # | Criterion (r4) | Proof (test path, result) |
|---|---|---|
| 1 | Migration 014 on an empty DB and on 001-013 with rows in every table | `tests/test_migration_014.py` `Migration014.test_criterion_1_*` (5 tests; the second inserts one row into each of the 20 older tables, checks them unchanged, `foreign_key_check` empty; the fourth checks `sheet`, `row`, `kl_formula`, the new vocabulary and that the old one is refused). Pass |
| 2 | A generated workbook: two month sheets, a Song Sao sheet, an archive sheet, line-broken headers, formulas plus cached values: every number exact with sheet and row; only the newest month and Song Sao read; a typed KL has a null formula; a formula without a cached value is rule 2; a missing required column fails naming it; a row without a machine is skipped | `tests/test_plan_import.py` `Reading.*` (27), `NotCalculated.*` (5), `SongSao.*` (8), `PlanTime.*` (3). Key tests: `test_every_number_of_a_line_is_stored_exactly_with_its_sheet_and_row`, `test_the_value_saved_beside_a_formula_is_read_and_the_formula_is_never_evaluated` (formula `=1+1`, saved 49.7: stored 49.7), `test_only_the_newest_month_sheet_and_song_sao_are_read`, `test_the_newest_month_is_by_year_then_month_*`, `test_the_kl_formula_text_is_stored_and_a_typed_kl_has_none`, `NotCalculated.test_a_formula_without_a_saved_value_is_rule_2_with_its_own_reason` (six operands), `test_a_missing_required_column_fails_the_import_and_names_it`, `test_a_row_without_a_machine_is_skipped_and_counted`, `test_columns_are_found_by_header_text_not_by_letter`, `test_the_header_may_be_on_any_row_up_to_30_*`, `SongSao.test_the_width_is_the_unlabelled_column_right_of_ong_rong`, `test_a_sheet_that_declares_a_wrong_size_is_read_to_its_last_row`, `PlanTime.*` (saved wins; absent, unparsable or empty falls back to received). **Fix round 1 (real workbook)**: `MergedAndReferenced.test_criterion_2_*` (10 tests: a cell inside a merged range takes the top-left value in every column, with `B:E` and `O` merged over two lines and a title merged over a whole row; a merged formula cell gives formula and saved value to the second row; a machine below its range's top-left is no line; a Song Sao pair takes its blank Dày from the first row through the KL formula, with `$G$12`, other-sheet references ignored, typed KL and own-row operands unchanged, two other rows ambiguous, width and metres borrowed the same way, a referenced cell with no saved value is rule 2 not calculated). Pass |
| 3 | Each R7 rule at its inclusive bounds; rule 5 over 6; Song Sao skips the metres part | `tests/test_plan_import.py` `Rules.*` (21 tests: 0.97/1.03, -1/+25 m, 0.95/1.05 for 2x, 5/300 mic, 50/3000 mm, 3%). Rule 5 over 6 cannot both fit inside the 5..300 mic range, so that test widens `Limits.thickness_range`. Rule 3 no longer exists. Pass |
| 4 | Host run on the real `KHSX  20.07.xlsx` through the worker on a scratch DB | **HOST** (orchestrator). `python -m hasc.plan_import --report "KHSX  20.07.xlsx"` prints the sheets read, lines and skipped rows per sheet, the count per rule 2, 4-9 and Tổng KL lệch per sheet, the plan time and its source, the seconds, the rows of every rule-2 line. Expected: `KHSX 12.26` 44 lines, all rule 5, 2 skipped; `khsx song sao` 12 lines, 10 rule 5, 2 rule 2, 5 skipped; plan time = the saved time, source `saved`. Fix round 1 expectation on the real file, to be checked by the orchestrator: `KHSX 12.26` unchanged, 44 lines all rule 5; `khsx song sao` 12 lines all rule 5 (rows 17 and 19 now ok with Dày 70 from rows 16 and 18); no machine line with a null customer where a merged range holds one. Not run here (no real workbook in the sandbox). The generated stand-in runs through the same report in `Report.test_report_prints_counts_per_sheet_and_rule_and_no_customer_product_code_or_folder` |
| 5 | Upload by HTTP then worker loop: one row, lines, `imported`; same bytes refused with the link; a corrupt zip is `failed` with no lines; Thử lại then the next loop | `tests/test_plan_page.py` `UploadAndWorker.test_criterion_5_*` (4 tests, plus `test_f06_*` and `test_a_workbook_the_reader_refuses_shows_its_own_reason_to_the_office`). Pass |
| 6 | Crash safety | `tests/test_plan_store.py` `CrashSafety.test_criterion_6_*` (4 tests, unchanged in substance: an exception after 3 of 6 lines leaves none and `failed`; `importing` at worker start returns to `received` and is imported once; a withdrawal during the parse leaves it `withdrawn` with no lines; a failure after a withdrawal stays withdrawn). Pass |
| 7 | Folder back-fill: stable file stored on the second scan; a changing size waits; same bytes as a web upload give one row; the folder unchanged; an unset `HASC_PLAN_DIR` logs once | `tests/test_plan_store.py` `FolderBackfill.test_criterion_7_*` (7 tests) and `test_f04_*`, `test_f07_*`, `test_f11_*`, `test_n04_*`. New: `test_criterion_7_xlsx_suffix_in_any_case_no_lock_files_no_other_types_and_no_subfolders` (`UPPER.XLSX` stored; `~$KHSX 12.11.xlsx`, a `.pdf`, a `.xls`, `plan.xlsx.tmp` and a folder named `sub.xlsx` are not). Pass |
| 8 | Machine lookup unchanged | `tests/test_plan_store.py` `MachineLookup.test_criterion_8_*` (a PDF in a plan folder answers `machine_for` identically while imports sit in all five statuses; `hasc/plans.py` imports no `plan_*` or `hasc.db`). `tests/test_plans.py` and `tests/test_row_machines.py` are unchanged and pass. Pass |
| 9 | Worker order | `tests/test_plan_store.py` `WorkerOrder.test_criterion_9_*` (and `test_f01_*`, `test_n03_*`, `test_n06_*`). Pass |
| 10 | Roles and upload limits with `.xlsx` | `tests/test_plan_page.py` `Roles.test_criterion_10_*` (9 tests: operator 403 on page, detail, upload, keep, correct, retry, restore, withdraw; employee and boss all but restore; admin all. Upload refuses "not a workbook named .xlsx", "a PDF named .xlsx", "a PDF named .pdf", "a workbook named .pdf", `.bin`, `.xls`, no extension, cap + 1 (413), empty; accepts exactly `MAX_FILE_SIZE` bytes named `EXACT.XLSX`). Pass |
| 11 | Keep and correct | `tests/test_plan_page.py` `KeepAndCorrect.test_criterion_11_*` (10 tests, plus `test_f08_*`; Keep is refused on rules 2 and 4 and allowed on 6-9). Pass |
| 12 | `current_plan_line` | `tests/test_plan_store.py` `CurrentLineCases.test_criterion_12_*` (17 tests with `test_f02_*` and `test_f09_*`; the plan-time source test is `test_criterion_12_plan_time_source_saved_or_received_and_the_name_never_counts`; the result carries `sheet` and `row`). **Fix round 1**: `test_criterion_12_the_second_row_of_a_merged_customer_is_found_by_that_customer` and `test_criterion_12_a_song_sao_row_whose_thickness_is_in_the_row_above_is_found_by_it` (generated workbooks with `B12:B13` merged; the second row is found by customer, thickness and width, with sheet and row). Pass |
| 13 | No AI call in import or check | `WorkerOrder.test_criterion_13_the_import_and_the_check_make_no_ai_call`; both end-to-end tests run with `NoReader` and assert `ai_calls` empty. Pass |
| 14 | Browser walkthrough, 1280 px and 390 px | `python scripts/khsx_walkthrough.py` builds made-up data (a generated workbook with a 38-line month sheet, a Song Sao sheet and every rule kind, one Keep, one correction, a withdrawn import, a failed file, a waiting file) through the real store and worker step, serves the site and screenshots it with Playwright Chromium. Images: list [1280](evidence/khsx-import/list-1280.png), [390](evidence/khsx-import/list-390.png); detail with open lines first, sheet and row, the formula text or "gõ tay", a Keep and a correction as handled [1280](evidence/khsx-import/detail-1280.png), [390](evidence/khsx-import/detail-390.png); admin list [1280](evidence/khsx-import/list-admin-1280.png), [390](evidence/khsx-import/list-admin-390.png); withdrawn import greyed with Khôi phục [1280](evidence/khsx-import/detail-withdrawn-admin-1280.png), [390](evidence/khsx-import/detail-withdrawn-admin-390.png); a failed file with the Vietnamese message and Thử lại [1280](evidence/khsx-import/detail-failed-1280.png), [390](evidence/khsx-import/detail-failed-390.png). Data tests: `Pages.test_the_detail_shows_the_kl_formula_in_small_text_or_gõ_tay_when_typed`, `test_criterion_14_data_a_withdrawn_import_is_greyed_with_khôi_phục_for_admin_only`. Pass |
| 15 | `./scripts/check` | Sandbox: passes, see "Check result" below. Host: **HOST** (orchestrator) |
| E2E 1 | Slice 1: component proof only | `Reading`, `NotCalculated`, `SongSao` and `Rules` in `tests/test_plan_import.py` (a real generated workbook read by openpyxl, then checked). Pass |
| E2E 2 | Slice 2: a stored `received` row and a folder file through the real worker loop to `plan_lines` | `tests/test_plan_store.py` `EndToEnd.test_slice_2_*` (`main` with a fake clock and sleep, `HASC_PLAN_DIR` from the worker env file; the folder file is an `.xlsx`; plan time source `saved`). Pass |
| E2E 3 | Slice 3: HTTP upload by an office account, worker loop, detail page, Keep, correct, withdraw, admin restore | `tests/test_plan_page.py` `EndToEnd.test_slice_3_*`. Pass |

R12: `tests/test_import_boundaries.py::test_plan_import_imports_no_web_reader_db_or_worker`. Pass.

## What carried over from run A

| Run A item | Now |
|---|---|
| TEST r1 F01 (import failure does not stop the read drain), F02 (microsecond stamps), F04, F07 (folder scan stability), F08 (withdrawn lines frozen), F09 (alias at lookup time), F11 (logs name no file) | Kept as built; the tests were moved to workbooks (`test_f01_*` ... `test_f11_*`) |
| F06 (Vietnamese message, raw error in the database) | Kept; a `PlanImportError` message ("Không tìm thấy trang KHSX tháng", "Thiếu cột «Rộng» ở trang KHSX 12.26") is shown as is because it names nothing private; any other error shows the general line |
| F10, N05 (note `kg` token rules) | Kept (`Rules.test_a_negative_note_weight_*`, `test_only_a_whole_number_token_matches`) |
| N03, N04, N06 (worker log, folder forgetting, reset after a failed write) | Kept (`test_n03_*`, `test_n04_*`, `test_n06_*`) |
| F03, F05, N01 (PDF column and core-word reading, Song Sao number runs, the Corona shift), F10's line-run part, rule 3, bag and unparsed lines | Gone with the PDF parser; the header texts and the cell columns replace them |
| F12, F13 (known limits) | Void: no run of numbers is guessed, and the plan time is the saved time |

## Fix round 1: merged cells and formula references

- Merged ranges. `<mergeCell ref>` entries are read from the sheet XML with a regular expression, since a read-only openpyxl sheet exposes no `merged_cells`; both read-only loads stay (no full load of the workbook). The sheet's XML is read through openpyxl's private `_get_source()`, which `requirements.txt` pins (3.1.5). Every cell inside a range, in every column, takes the top-left cell's value, for the formula read and the value read each from its own top-left (so a merged formula cell gives its formula text and its saved value). A top-left cell with no value copies nothing. A range is clipped to the rows and columns the sheet holds.
- A row is a line by the machine written in its own first column, before any fill, and `skipped` counts rows by their written cells. A section title merged over a whole row is skipped as before. A machine merged down two rows gives one line (the top row); the lower row has no machine of its own and is skipped.
- Operands from the KL formula. In the KL/cuộn formula text, a cell reference (`G16`, `$G$16`, any case) whose column is the thickness, width or metres column, on one other row of the same sheet, replaces that operand with the referenced cell's saved value, its text and its not-calculated flag. References to other sheets (`Sheet!G5`, `'Sheet 1'!G5`) and function names such as `LOG10(` are not references. An operand the formula also takes from its own row, or from two different other rows, keeps the current reading, and so does a line with a typed KL. Nothing is added to the schema: the stored Dày is the borrowed number, and the formula text stays beside it.
- Judgment call: the referenced cell is read after the merged fill, so a merged referenced cell gives its top-left value.
- The sandbox had no `~/.venv`: it was created with `python3 -m venv ~/.venv` and `pip install -r requirements.txt` to run the checks.

## Check result

Sandbox, on the tree of the last commit (fix round 1): `./scripts/check` ended `==> All checks passed successfully.` (import boundaries `Ran 6 tests` OK; full suite `Ran 1033 tests in 695.441s` OK; scorer `Ran 22 tests` OK). Run A's last commit had 1022 tests; the workbook run had 1020 (PDF-only tests removed, workbook tests added) and fix round 1 adds 13. Host: **HOST** (orchestrator).

## UI work (ui-work skill)

- Not a new design direction: the page keeps run A's layout and tokens (`office_base.html`, `.card`, `.badge`, `.btn`, `.table-wrap`). `ui-ux-pro-max` ran in run A and recommended Swiss-style minimalism for a table-heavy office tool, which the office pages already are; its palette and fonts were not adopted (no new design system). This run changed content only: sheet and row replace page and position, the formula text or "gõ tay" is small muted text (`.plan-formula`), the counts lose "túi" and "không nhận dạng", and the upload label asks for `.xlsx`.
- Seen in the first screenshots and fixed: the formula text repeated on every row of the all-lines table made 38 tall rows. The table now marks only a typed weight ("gõ tay"); the open and handled cards carry the formula text.
- `~/Projects/agent-stack/LysOmarchy/design/taste.md` does not exist in this sandbox: the direction is UNPROVEN against Lystiger's taste file.

## Choices the spec left open

- Required columns. Standard: Máy, Dày, Rộng, Số cuộn/1 lượt, Chạy số mét, Số cuộn, Tổng mét, KL/cuộn, Tổng KL (all eight numbers plus the machine). Song Sao: STT, Dày, Số cuộn/1 lượt, Chạy số mét, Chạy số cuộn, KL/1 cuộn, Tổng KL and the `Ống Rộng` header (for the width). Customer, order date, product, code, core and note are optional. A missing optional column gives null. A header without the machine and a `Dày` cell is "no header row" ("Không tìm thấy dòng tiêu đề (Máy, Dày) ở trang X").
- The machine is read from the column of the `Máy` (or `STT`) header, which is column A in the real sheets, rather than from column A by position.
- Song Sao headers the spec did not give: `KL/1 cuộn` (P) and `Tổng KL` (Q) are matched by `kl/` and `tổng kl`; columns B to F are taken to be the standard ones (Khách hàng, Ngày nhận, Loại, CT, Lõi). If the real texts differ, the import fails naming the column.
- A Song Sao sheet is read only beside a month sheet; with no month sheet the import fails.
- `KHSX MM.YY` is matched as `khsx`, optional spaces, a month 1 to 12 (one or two digits) and a two-digit year, after trimming and folding case: `KHSX 9.26` counts as September 2026, `KHSX 13.26` is not a month sheet.
- A cell is read from the saved value first. A numeric cell is stored as a real as saved; its text is Excel's General look (15 significant digits, comma decimal). A text cell is parsed with r3's number rules and keeps its written text. A date cell in the order date is shown as `dd/mm/yyyy`.
- "Not calculated" is flagged when the formula cell of Dày, Rộng, Chạy số mét, KL/cuộn, Số cuộn or Tổng mét has no saved value; a missing saved value in Số cuộn/1 lượt or Tổng KL does not ask about the line.
- `docProps/core.xml` is read with a regular expression, not an XML parser, and openpyxl refuses a file whose `dcterms:modified` it cannot parse, so such a file is opened again without `core.xml` and takes the time received.
- `reset_dimensions()` is called on each sheet because a read-only openpyxl sheet stops at its declared size, which a file may state wrongly.
- Rule numbers keep their r3 values (2, 4 to 9); rule 1 (bag, unparsed) and rule 3 no longer occur. The check status `none` and the layouts `bag`, `unparsed` were removed from the schema, since the migration is edited in place anyway. `lines_skipped` counts filled rows below a header with no machine; it replaces `pages` in the counts.
- Folder scan: it does not test the `PK` magic (a wrong file named `.xlsx` is stored and ends `failed`, visible with its reason, rather than silently ignored); the upload does.
- `current_plan_line` orders by line id (the month sheet, then Song Sao, each by row) instead of by page and position.
- The page shows the printed weight with at most two decimals (`49,69` for a saved 49.6872); the stored real is exact. Rule 9's reason uses the same format ("in 60 kg", not "in 60,0 kg").
- Vietnamese texts DEV wrote for r4: "Chưa chọn tệp Excel.", "Tên tệp phải có đuôi .xlsx.", "Tệp này không phải tệp Excel (.xlsx).", "Không đọc được tệp Excel (tệp hỏng hoặc không phải KHSX)", the reasons "Không tìm thấy trang KHSX tháng", "Thiếu cột «...» ở trang ...", "Không tìm thấy dòng tiêu đề (...) ở trang ...", the rule 2 reason "tệp chưa được Excel tính lại", the time source "giờ lưu trong tệp", the count "hàng bỏ qua", "công thức trong tệp" and "gõ tay".
- Kept from run A: `plan_files.uploaded_by`, `withdrawn_by` and `plan_line_edits.user_id` count as account uses; `--once` repeats until a loop does nothing; the migration tests that list applied migrations expect `014_plan_import.sql`.

## UNPROVEN

- The real `KHSX  20.07.xlsx`: counts, the saved time and the import seconds (criterion 4, host). The fixtures follow the structure in spec r4's facts; the Song Sao header texts of P and Q and the columns B to F of that sheet are assumed (see above).
- Whether an Excel-saved file keeps `docProps/core.xml` `dcterms:modified` in the form the regular expression reads (`2026-12-11T05:49:05Z` per spec r4: yes, same form).
- Memory and time of two read-only loads of a large workbook on the office PC.
- Alias consistency after a names-file change (F09) is covered by tests with an injected map and with the env file; the live names file of the office PC is not read here.

## KHSX import, fix round 2: styled file pickers (013 run A2)

No browser-default file chooser. The Kế hoạch upload (`#plan-file`), the Excel correction upload (`#correction-file`) and the operator photo buttons use the site's `.file-pick` group: a `.btn btn--secondary` label with the input lying invisibly over it (works without JavaScript), then a `.file-pick__name` line (`aria-live="polite"`, "Chưa chọn tệp" or "Chưa chọn ảnh", "Đã chọn: <name>" after a choice). One copy of the name code now lives in `hasc/web/static/js/ui.js` (`setUpFilePick`); the inline script in `operator.html` is gone. The operator rules are unchanged: choosing with one input clears the other, a cancelled picker keeps the other's photo. The Kế hoạch area (`file-pick--drop`) also takes a dropped file and tints on hover. A required file field that is empty marks its group (`.file-pick.is-invalid`) and puts the red note under the group, not inside the button.

Tests: `tests/test_file_pick.py` `TestFilePickPages.test_plans_page_has_a_styled_picker_with_the_same_field`, `test_correction_form_has_a_styled_picker_with_the_same_field`, `test_operator_page_keeps_its_two_inputs_per_photo`, `test_the_name_script_lives_in_ui_js_only` (id, name, accept, required kept; every file input sits in `.file-pick__option` in `.file-pick`; no `file-input` class on the three pages). The operator tests in `tests/test_operator.py` pass unchanged.

Browser run (Playwright Chromium, scratch DB, made-up data, `python scripts/upload_shots.py`; the behaviour checks below were a throwaway script, not committed): empty text, drop sets `input.files` and the name, hover class on dragover and cleared on drop, group marked invalid on an empty submit and cleared by choosing, operator clear-the-other and cancelled-picker cases. All pass.

Screenshots (`evidence/khsx-import/`): Kế hoạch empty [375](evidence/khsx-import/upload-plans-empty-375.png) [1440](evidence/khsx-import/upload-plans-empty-1440.png), file hovering [1440](evidence/khsx-import/upload-plans-dragover-1440.png), file chosen [375](evidence/khsx-import/upload-plans-chosen-375.png) [1440](evidence/khsx-import/upload-plans-chosen-1440.png), nothing chosen on submit [375](evidence/khsx-import/upload-plans-missing-375.png) [1440](evidence/khsx-import/upload-plans-missing-1440.png); correction form empty [375](evidence/khsx-import/upload-correction-empty-375.png) [1440](evidence/khsx-import/upload-correction-empty-1440.png), chosen [375](evidence/khsx-import/upload-correction-chosen-375.png) [1440](evidence/khsx-import/upload-correction-chosen-1440.png); operator form empty [375](evidence/khsx-import/upload-operator-empty-375.png) [1440](evidence/khsx-import/upload-operator-empty-1440.png), a photo chosen [375](evidence/khsx-import/upload-operator-chosen-375.png) [1440](evidence/khsx-import/upload-operator-chosen-1440.png). Fixed after looking: the "Tải lên" button sat low beside the dashed area (now level with "Chọn tệp KHSX" and it no longer jumps when the error note opens); the correction row put the name under the button (now beside it).

Other native controls on the Kế hoạch list and detail pages: none unstyled. The only inputs are the hidden ones and the "KL/cuộn đúng" text field (already styled by `.plan-correct`); there is no select, checkbox, radio or date field; both tables use the site's table and `.table-wrap`. One native default found and fixed: the `<code>` with the KL formula showed in the browser's monospace; it now uses `--font-mono`.

Left alone (outside this round): `ai.html` (`#zalo-qr-file`) still uses `input.file-input` with the browser's English "No file chosen", so that CSS stays. It is the same one-block change if wanted.

## KHSX import, fix round 3: workbook XML and formulas read with real parsers (013 run A2, TEST r3)

One cause behind R3-01 to R3-03: `hasc/plan_import.py` read XML and formula text with regular expressions. The regexes `MERGE_CELL`, `MODIFIED`, `SHEET_REF` and `CELL_REF` are gone.

| Finding | Fix | Tests (new; checked against 100531e, where the cases the old regexes did not already handle fail) |
|---|---|---|
| R3-01 (blocking) | `_borrowed` tokenizes the KL formula with `openpyxl.formula.tokenizer.Tokenizer` and looks only at `OPERAND`/`RANGE` tokens. Only a plain same-sheet single cell lends an operand. A token with `!` (any sheet qualifier, quoted or not, Unicode names included) or `:` never lends, and when it reaches the thickness, width or metres column that operand is not borrowed at all, so the own-row reading stays. A string literal is a `TEXT` token, never a reference. A formula the tokenizer rejects, or one holding a function token with `:` or `!` (`G12:INDEX(`), borrows nothing. | `MergedAndReferenced.test_r3_01_a_qualified_or_quoted_or_ranged_reference_to_the_thickness_lends_nothing` (11 shapes: unquoted Unicode sheet `Đơ!G12`, quoted sheet, sheet range, quoted `"G12"`, range term, function-ended range, whole column, plain beside a range, plain beside a qualified ref), `..._a_qualified_width_or_metres_reference_keeps_the_own_row_reading`, `..._an_unreadable_formula_borrows_nothing`, `..._the_real_song_sao_formula_still_borrows_the_row_above` (`=G16*I17*0.93*N17*0.000001`); `CurrentLineCases.test_r3_01_a_foreign_sheet_a_string_or_a_range_never_replaces_the_target_of_another_row` (the 64.4 kg target at 70 x 1000 stays) |
| R3-02 (blocking) | `saved_time` parses `docProps/core.xml` with `xml.etree.ElementTree` and finds `{http://purl.org/dc/terms/}modified` whatever prefix binds it. | `PlanTime.test_r3_02_the_save_time_is_found_under_any_prefix_bound_to_the_dublin_core_terms_namespace` (renamed prefix, default namespace), `..._a_modified_element_of_another_namespace_is_not_the_save_time`, `..._a_broken_core_part_has_no_save_time`; the missing, malformed and timezone cases are the existing `PlanTime` tests; `CurrentLineCases.test_r3_02_a_save_time_under_another_xml_prefix_still_orders_the_versions` (older save received later does not replace the newer 49.9 kg) |
| R3-03 (blocking) | `_merged` streams the sheet part through `ElementTree.iterparse`, matches `{spreadsheetml main}mergeCell` (and the strict namespace) and clears each element; the sheet tree is never held. | `MergedAndReferenced.test_r3_03_merge_ranges_are_read_whatever_the_quote_style_or_prefix` (single quotes, spaces around `=`, a prefixed `mergeCell`; customer, KL and formula reach the second row, rule 5) |
| R3-05 (P3) | `.plan-formula code` wraps (`white-space: normal`, `overflow-wrap: anywhere`; `.num` had forced one line), `.plan-item` has a `minmax(0, 1fr)` column, the phone `.plan-correct` form may shrink below its input. | `scripts/khsx_shots.js` measures `document.documentElement.scrollWidth` in Chromium on a 330-character formula and fails above the viewport: 390 at 390 px, 1440 at 1440 px |
| R3-04 (P3) | The all-lines table shows the KL formula of every formula row (and "gõ tay" for typed), in a 20 rem box that scrolls inside `.table-wrap`. | `Pages.test_the_detail_shows_the_kl_formula_in_small_text_or_gõ_tay_when_typed_in_both_lists` |
| Toast over the top bar | (Superseded by fix round 4 below: the bottom edge covered `Gửi`.) Under 900 px the toast region sat at the bottom edge (safe-area aware), so it never covered the sticky top bar; the review page's Lưu button is in its header, not at the bottom. A field error is now one inline note (`refuse` in `ui.js` no longer also pops a toast). Server messages and `review.js` errors still toast. | Browser: `scripts/upload_shots.js` asserts the toast region starts below the Menu button at 375 px |

Screenshots, made-up data, scratch DB (`scripts/khsx_walkthrough.py`, `scripts/upload_shots.py`): long formula detail [390](evidence/khsx-import/detail-longformula-390.png) [1440](evidence/khsx-import/detail-longformula-1440.png); nothing chosen on submit, one message [375](evidence/khsx-import/upload-plans-missing-375.png) [1440](evidence/khsx-import/upload-plans-missing-1440.png); toasts at the bottom [375](evidence/khsx-import/upload-plans-toasts-375.png) [1440](evidence/khsx-import/upload-plans-toasts-1440.png). The other `upload-*` and the plan list and detail images were retaken too (the detail now has the formula in the all-lines table). Fixed after looking at the 390 detail: the formula ran past its card, the "Lưu số sửa" button hung over the card edge, and the all-lines row was a tall sliver with the formula squeezed; the walkthrough also gained a fifth made-up file (id 4, the long formula), so the waiting file is now id 5.

Not changed, by scope: no expanded-size ceiling on the sheet XML before the worker reads it (named in the TEST r3 criterion 8 row). Real-file run of the report on the host workbook is still **HOST**.

Sandbox, `./scripts/check` (`~/.venv`, openpyxl 3.1.5) before the last CSS-only tweak (the all-lines formula box), then `tests.test_plan_page` and `tests.test_file_pick` again on the final tree (both OK): `==> All checks passed successfully.` Import boundaries `Ran 6 tests` OK; full suite `Ran 1047 tests in 779.5s` OK (fix round 1 had 1033: 14 new); scorer `Ran 22 tests` OK.

## KHSX import, fix round 4: whole-row ranges and phone toasts (013 run A2, TEST r4)

| Finding | Fix | Tests / proof |
|---|---|---|
| R4-01 (blocking) | `_columns_of` in `hasc/plan_import.py`: a range with no column bounds (`10:10`, `$10:$12`) covers every column (`MAX_COLUMNS`, XFD); a range with no row bounds (`G:G`, `A:Z`) already covered its columns. Either one that reaches the thickness, width or metres column blocks borrowing that operand, so `=G12*0+65.1+0*SUM(10:10)` keeps the own-row Dày 35 and scores rule 6. A range in other columns (`SUM(A:A)`) still lets `G12` lend. | `MergedAndReferenced.test_r4_01_a_range_with_no_column_bounds_covers_every_column_and_blocks_borrowing` (whole row, `$10:$12`, `10:12`, `G:G`, `A:Z`, and the bounded `G10:G10` control), `..._test_r4_01_a_range_in_other_columns_still_lets_the_thickness_borrow`, `CurrentLineCases.test_r4_01_a_whole_row_or_whole_column_range_never_replaces_the_target_of_another_row` (SQLite: the 64.4 kg target at 70 x 1000 stays). Without the fix the whole-row, `$10:$12` and `10:12` cases and the borrow test fail (the store test fails from its first case on, as the wrong newer file then stays current). The real Song Sao `=G16*I17*0.93*N17*0.000001` still borrows: `test_r3_01_the_real_song_sao_formula_still_borrows_the_row_above` is unchanged and green. |
| R4-02 (P3) | Under 900 px the toast region starts at `top: 4.5rem` (72 px), under the 56 px sticky top bar of the office frame and the 65 px site header of the operator frame. Nothing is at the bottom edge any more, so no toast can sit over `Gửi` or `Tải lên`. The `toast-up` animation went with the bottom placement. | Chromium hit test at 375 px with two toasts showing (`scripts/upload_shots.js`, `assertTappable`: the topmost element at the centre of the control must be the control): Menu, Kế hoạch `Tải lên`, operator `Gửi` (office frame and operator frame, and with `Gửi` scrolled to 32 px above the bottom edge), operator-frame `Tài khoản`. All pass. Against the previous CSS the `Gửi` test fails (centre y=780, covered by the toast `span`). |

Screenshots (made-up data, `scripts/upload_shots.py`), opened and checked: [Kế hoạch toasts 375](evidence/khsx-import/upload-plans-toasts-375.png) (retaken; Menu and `Tải lên` clear), [operator toasts 375](evidence/khsx-import/upload-operator-toasts-375.png) (new; Menu and `Gửi` clear). `upload-plans-toasts-1440.png` is unchanged by the CSS (the phone rule does not apply) and was left as it was.

Known limit, kept: a toast (5 s, 8 s for an error) can sit over content that has scrolled up under it, as any fixed overlay does; it never covers the bar and never the foot of the page. R4-03 (the tabs need JavaScript) is not changed, by instruction.

Sandbox: `~/.venv` does not exist in this sandbox, so `./scripts/check` ran with `PYTHON=/tmp/venv-hasc/bin/python` (a venv built from `requirements.txt`, openpyxl 3.1.5).

## UI polish A+B+C (branch `feat/ui-polish`)

**Design record.** ui-ux-pro-max (`search.py "factory production OCR review dashboard back-office data-dense forms Vietnamese" --design-system`) suggested Data-Dense Dashboard with a blue/amber palette. The brief overrides it ("keep the existing palette and tokens"), so the site keeps its own `--color-*` tokens and Inter. Only the five badge tones are new (green, amber, blue, red, slate, each with its own background and border). `~/Projects/agent-stack/LysOmarchy/design/taste.md` was read from the host's mounted copy: light mode, sans type and medium radius rank well in it, and the existing site already has all three, so nothing was restyled. The taste file says Data-Dense is Lystiger's weakest density; the changes therefore add room (13px badges, 44px fields) instead of density.

**Proof.** Tests `tests/test_ui_polish.py` (22 tests: `BadgeCss`, `Macros`, `Pages`, `PlanBadges`, `NoBrowserDefaults`, `Layout`, `DateParsing`). `./scripts/check` result: `Ran 1084 tests in 857.328s OK`, `Ran 22 tests ... OK` (scorer), `All checks passed successfully.` Browser check `scripts/ui_check.js` on `scripts/ui_seed.py` data, last lines:

```
ok   1440 /operator
ok   1440 /login
ok   1440 /forgot-password
36 page checks, 0 problems
```

It checks, per page at 375 and 1440 px: page width, sidebar height against page height (desktop), file inputs outside `.file-pick`, `appearance` of every select and whether its longest option fits, every date field is a dd/mm/yyyy box that sends ISO, one height for one-line fields, badge text contrast >= 4.5:1 and size >= 12.5px (computed from styles), and Kế hoạch actions on one line. Before the fixes it reported the cut options of the status select at 375 px and fields of 44 and 45 px; both are fixed. Screenshots: `evidence/ui-polish/` (same names as `runs/ui/before/`). Rebuild: `python scripts/ui_seed.py <empty dir>`, serve with `HASC_DB_PATH=<dir>/hasc.db`, then `node scripts/ui_shots.js <url> <out>` and `node scripts/ui_check.js <url>`.

**Choices.**

- One macro file `hasc/web/templates/_badges.html` owns the status-to-tone table (`status`, `count`, `badge`). `plans_page.STATUS_BADGES` is gone. Tone icons (check, !, ring, x, dash) are CSS masks, so colour is not the only signal.
- "Đã xử lý" and "Đã giữ/Đã sửa" (a plan line someone resolved) are neutral, like "hàng bỏ qua". "Đã vô hiệu hóa" (account) is neutral like "Đã gỡ", not red. "Đang tải (n lần)" (Zalo) is info. "Đã lưu, chờ xử lý" (Zalo) is info. AI call outcomes: Tốt success, interrupted warning, other failures danger.
- Dates: ui.js turns every `input[type=date]` into a text box (`dd/mm/yyyy`, typed with auto slashes) plus a calendar button that calls `showPicker()` on the hidden native input, which stays in the form with its name, so the server still receives `yyyy-mm-dd`. On a coarse pointer (phone) the box is read-only and a tap opens the native date wheel. Without JavaScript the native input shows. The calendar popup itself is the browser's own.
- Selects: one global rule (not a class), so a new select cannot be forgotten. Fields are 44px high; `.plan-correct` and the row menu keep their smaller size on purpose.
- Sidebar: the `<aside>` is now absolutely positioned at the full height of the page with a sticky 100vh inner box, so the dark column has the page's height and the menu stays in view.
- Hồ sơ list below 640 px is one card per sheet (same cells, same link). The upload list switches to cards by container width (`@container`), so it also becomes cards in the narrow side column on a desktop. Accounts and AI tables still scroll inside their own box on a phone.

**Seen but not changed.** On /operator a sheet with status Lỗi still shows "Hợp lệ" in "Kết quả kiểm tra" (the template shows it whenever there are no problems and the status is past reading). That is existing behaviour, not styling.

## UI polish A2: restraint pass (branch `feat/ui-polish`, after Lystiger rejected round 1)

**Goal.** Kế hoạch list was a mess (six pills per row, `ok 0` pills, normal states as loud as Lỗi, a repeated "giờ lưu trong tệp", underlined names, a stretched error row, Gỡ as a full button). Rules 1-8 of the brief now apply on every page. Style followed: Astryx Neutral (rank 1 for a review workspace in `taste.md`): quiet neutral surfaces, one type scale, medium radius, normal density. ui-ux-pro-max was not re-run; round 1's design record stands.

**What changed.**

- `_badges.html` keeps the one mapping and adds the `text` variant. `status()` returns a badge only for action states (`needs_review`, `failed`, `open`, `needs_check`, `interrupted`, `timeout`, `invalid_reply`, `transport_error`) and status text (an 8 px dot in the tone colour, plain words, no box) for everything else. `count()` prints nothing for 0. New `counts()` prints "**38** dòng · 28 ok · 2 đã xử lý · 2 bỏ qua" as one muted line, zero counts left out, then the `cần xem lại N` badge only when N > 0. The `icon=false` plain badge and `badge--zero` are deleted (no caller was left).
- Kế hoạch list: name cell is weight 500, no underline (underline on hover/focus), one line with ellipsis, full name in `title`, source as a muted second line. The header says "Giờ kế hoạch (trong tệp)" once; only a row whose time is "theo giờ nhận" shows its source. Error text is one muted ellipsis line. Actions are three fixed slots (Xem, Thử lại on failed rows only, ⋯ menu), so every button has one width. Gỡ and Khôi phục live in the ⋯ menu (same `row-menu` as accounts). A withdrawn row is muted in every cell and button, not by dimming the whole row, so an open menu stays readable.
- Tables everywhere: header text muted, 600, 13 px; equal cell padding and vertical centring; tabular figures; numeric columns (`num-col`) right-aligned on plan detail and the AI tables; account rows have one height with or without a menu; last-row menus open upward so they stay inside the page.
- Per page: `ok`, `Đã nhận`, `Đã nhập`, `Hoạt động`, `Trực tuyến`, `Ngoại tuyến`, `Đang xử lý`, `Hợp lệ` and the like are status text. "Quá hạn" is status text too (its row is already tinted). Chủ sở hữu, a form code and an account-history action are plain text, not badges. A cell never holds two badges (Tổng KL lệch next to cần xem lại becomes text).
- Phones: accounts, the reset-request table and the history table were scrolling sideways (round 1 and before); they are now one card per row (`stack-phone`), so Trạng thái and Thao tác are reachable.
- `scripts/ui_seed.py` now writes a few account events and one pending reset request so the accounts and history pages can be looked at with data.

**Proof.** `tests/test_ui_polish.py` (28 tests): the mapping returns `text` for normal states and `badge` for action states, `count(…, 0)` is empty, `counts()` omits zeros and has one badge only for open lines, one badge per cell on the sheet list and the plan list, Xem always / Thử lại only on failed rows / Gỡ and Khôi phục in the menu. Two older tests in `tests/test_plan_page.py` and one in `tests/test_account_pages.py` were changed for the new copy and class names ("bỏ qua" instead of "hàng bỏ qua", "(trong tệp)" once in the header, `event-label--`). `./scripts/check`: `Ran 1090 tests in 504.150s OK` (full suite), 22 scorer tests OK, `==> All checks passed successfully.` Sandbox: `~/.venv` did not exist, so I built it from `requirements.txt` with `uv`.

`scripts/ui_check.js` now also reports the badge count per page, fails on a table cell with two badges, a badge with a 0 count, a Kế hoạch row with two badges, an underlined link in a table cell (measured with the mouse parked), a desktop table row taller than 1.6x its table's median, and measures selects inside row menus while open.

```
ok    375 /office  (3 badges)
ok    375 /office/sheets/1  (0 badges)
ok    375 /office/sheets/2  (2 badges)
ok    375 /office/sheets/3  (1 badges)
ok    375 /office/sheets/6  (1 badges)
ok    375 /office/upload  (0 badges)
ok    375 /office/forms  (0 badges)
ok    375 /office/plans  (4 badges)
ok    375 /office/plans/1  (11 badges)
ok    375 /office/plans/3  (1 badges)
ok    375 /ai  (1 badges)
ok    375 /admin/accounts  (2 badges)
ok    375 /admin/accounts/history  (0 badges)
ok    375 /account  (0 badges)
ok    375 /change-password  (0 badges)
ok    375 /operator  (3 badges)
ok    375 /login  (0 badges)
ok    375 /forgot-password  (0 badges)
ok   1440 /office  (3 badges)
ok   1440 /office/sheets/1  (0 badges)
ok   1440 /office/sheets/2  (2 badges)
ok   1440 /office/sheets/3  (1 badges)
ok   1440 /office/sheets/6  (1 badges)
ok   1440 /office/upload  (0 badges)
ok   1440 /office/forms  (0 badges)
ok   1440 /office/plans  (4 badges)
ok   1440 /office/plans/1  (11 badges)
ok   1440 /office/plans/3  (1 badges)
ok   1440 /ai  (1 badges)
ok   1440 /admin/accounts  (2 badges)
ok   1440 /admin/accounts/history  (0 badges)
ok   1440 /account  (0 badges)
ok   1440 /change-password  (0 badges)
ok   1440 /operator  (3 badges)
ok   1440 /login  (0 badges)
ok   1440 /forgot-password  (0 badges)
36 page checks, 0 problems
```

**Pages, each looked at in `evidence/ui-polish/<page>-375.png` and `-1440.png`.** (Page = rules 1-8 checked, then what I changed after looking.)

- **Hồ sơ list** (`office`): status is text except the badges for Cần kiểm tra and Lỗi; rows equal height; 375 cards keep the one action. Nothing to change after looking.
- **Hồ sơ detail** (`office_sheets_1, 2, 3, 6`): header shows the status as text with one badge for "ô cần kiểm tra" or "Lỗi"; "gửi lại" became text so the line holds at most the action badges. The review grid has its own header style and was left alone.
- **Kế hoạch list** (`office_plans`): the first render at 1440 squeezed the file name to "KHS…" because dates, counts and three buttons took the width. I shrank the cell type to 14.4 px, the button slots to 64/80/36 px and the error note to 9 rem; names now show in full up to about 28 characters, then ellipsis. At 375 the ⋯ sat far from Xem; I made the phone actions a plain row. At 375 the first link looked underlined in the screenshot because the mouse was still over it after login, so `ui_shots.js` and `ui_check.js` now park the mouse.
- **Kế hoạch detail** (`office_plans_1`): counts are one muted line with one badge; the page header said "Đã nhập Tải lên…" with no gap, fixed; the "cần xem lại" badge repeated on all 8 cards under a heading "Cần xem lại (8)", so the cards use status text and the badge stays in the all-lines table; header Gỡ moved into ⋯.
- **Operator upload and "Biểu mẫu đã gửi"** (`operator`, `office_upload`): progress and result are text; "Đang xử lý" was a blue badge, now text; Cần kiểm tra and Lỗi stay badges; the red problem list is unchanged.
- **Biểu mẫu in** (`office_forms`): the form code was a grey badge; it is now plain text in the meta line.
- **AI** (`ai`): "Chưa chạy", "Chưa gửi", "Đang tắt", "Đang bật" are text; "Chưa chứng minh" stays a badge (a health alert). Number columns were left-aligned; right-aligned them. Reasons in the Zalo inbox table are one ellipsis line.
- **Accounts list** (`admin_accounts`): status and online are text; the "Yêu cầu đặt lại MK" badge is the only badge in its cell; "Chủ sở hữu" is muted text. Row heights differed (a row with no menu was shorter) and the 375 table scrolled sideways with the menu out of reach; fixed both.
- **Accounts history** (`admin_accounts_history`): the action label was a grey pill, now text. The seed had no events, so I added some; at 375 the table collapsed into tall narrow cells, so it is a card per event now.
- **Account** (`account`): "Đang chờ" is status text; nothing else to change. **Login, forgot and change password** (`login`, `forgot-password`, `change-password`): no tables, badges or counts; nothing to change.

**Seen, not changed.** The review grid in Hồ sơ detail and the long all-lines table in plan detail still scroll sideways inside their box on a phone, as designed before round 1. The 375 plan detail "Lưu số sửa" button wraps onto two lines.

## UI polish A3: compact phone cards, one row menu, no "Hợp lệ" on failed sheets (branch `feat/ui-polish`)

Each line says what I saw in `evidence/ui-polish/<page>-375.png` / `-1440.png`, taken after the change.

- **Kế hoạch list** (`office_plans`): at 375 every import is one card of 116-172 px (was about 400): name and status on line 1, muted "Nhận 11/12 11:09 · Kế hoạch 11/12 10:30" on line 2, counts and the `cần xem lại` badge on line 3, then Xem / Thử lại / ⋯. The failed import has no counts and no plan time, so it shows the error note in their place. On the first render line 2 read "11:07Kế hoạch" because the status column took width from it; line 2 now spans under the status, and `ui_check` fails if either time is cut off. The withdrawn row had its date dimmed but its time not; the time sits in an element now, so the whole row is evenly muted. At 1440 the table is unchanged, with the full dd/mm/yyyy dates. The source line ("Tải lên từ web · lan") is not shown on a phone card; it stays in the name's tooltip and on the desktop row.
- **Operator "Biểu mẫu đã gửi"** (`operator`): at 375 and in the 1440 side column each upload is a card of 94-123 px with no label column: "T2 · Ca 3 · 10/12 · Tờ 1 · mặt trước" and the status on the right (the sheet text wraps to a second line beside a wide badge), the send time muted, then the check result. T3 with status Lỗi shows no result line; the three read sheets show "Hợp lệ", the two unread ones "Đang xử lý", and the flagged one its "Cuộn 4: Không đọc được".
- **Accounts** (`admin_accounts`): the "Thao tác ▾" text button is now the same ⋯ button as Kế hoạch, in the same size. At 1440 it sits in the Thao tác column and its menu (role, reset, logout, disable) opens right-aligned under it; at 375 it sits left under the card and the menu opens inside the screen (x 33 to 303 of 375). Panels were opened and measured at both widths; no page scrolls sideways.
- **Kế hoạch detail** (`office_plans_1`): the header ⋯ already was this button; it now has the aria-label "Thao tác" like the others. No visible change.
- **Hồ sơ list** (`office`), sheet details, upload, forms, AI, account pages, login: no change in markup or style; the screenshots only differ by the seed's new timestamps. Hồ sơ cards at 375 are 170 px, inside the 200 px limit.

`scripts/ui_check.js` now also fails when a list card (`.sheet-table`, `#plan-list`, `.table-stack` rows) is taller than 200 px at 375 px, or when a plan card's line 2 is cut off. Run against the seed: Hồ sơ 170 px, Kế hoạch 116-172 px, operator 94-123 px. With the limit at 120 px the same check reports 15 cards, so it does fail.

**Seen, not changed.** A failed sheet that still has flagged cells from an earlier read shows no result line either (the brief says a failed sheet shows nothing). The row-menu panel at 601-900 px on the accounts page was not looked at.

## UI Carbon: the new look from Lystiger's mockup (branch `feat/ui-carbon`)

**Direction.** The brief is `runs/ui/carbon-mockup.png` (IBM Carbon style). `ui-ux-pro-max` was run (`--design-system "factory production data office admin Carbon enterprise dashboard table"`); it proposed a dark glassmorphism style, which does not fit a light office tool and was not used. `taste.md` ranks light, sans, normal-density, medium-radius styles first and "sharp" corners low; the mockup is square-cornered, and taste.md says a project brief overrides it, so the mockup won. Tokens (`:root` in `app.css`): primary #0f62fe (hover #0353e9), page white, borders #e0e0e0, layer #f4f4f4, text #161616, muted #525252, warning #fcf4d6 / #8e6a00, danger #da1e28, success #24a148 (marks) with #0e6027 for text, radius 2 px. I sampled the mockup's sidebar (about #171919) and used #1b1f21; the brief's #21272a was lighter than the picture.

**Compare image.** `evidence/ui-carbon/compare-plan-detail.png`: the mockup on top, the real page (`/office/plans/4#line-41`, seeded line 12, "Công ty Nhựa Đông Á") below, both 1672x941. I opened it. Differences I left, and why:

1. **Top bar.** The logo replaces "IBM | HASC Vietnam Co., Ltd."; the search, bell, help and app-grid icons are not drawn (no function in this app).
2. **Sidebar.** Same groups, items, icons, active fill and 4 px bar, user at the bottom with a menu holding "Tài khoản của tôi" and "Đăng xuất". There is one extra row, "Thu gọn", above the user: the existing collapse-to-icon-rail control, kept because removing a working feature was not asked for. The bar is #4589ff, not #0f62fe, because #0f62fe is 2.4:1 on the dark column.
3. **Table.** No checkbox column (it would do nothing), no "#" column (it repeated the row number of the next column), no "⋯" button beside the filter (nothing to put in it). Dày and Khổ read "1200" where the mockup reads "1.200": the page shows the text the workbook has.
4. **Search box and filter.** Borders are #8d8d8d (3.3:1) where the mockup's are light grey (fails the 3:1 rule for fields). The status filter has 2 px corners; the mockup's is a pill (brief: square or 2 px).
5. **Weights.** The served Inter has 400, 500, 700 only, so "semibold" 600 renders as 700; titles and tile numbers look a little heavier.
6. **Panel.** Extra lines the mockup lacks, kept from today's page: "Lý do cần xem lại: …", "Mục tiêu" when there is one, the "Tổng KL lệch" badge, and who handled the line. The typed-value box wraps under its label below 1600 px (28 rem panel at 1600+, 26 rem below).
7. **Tiles.** "Tổng KL (tệp)" / "(tính)" show a muted "từ 37/38 dòng" when some lines have no value, so a partial sum is not passed off as a total. With the panel open between 1200 and 1599 px the tile icons are hidden so the labels fit.
8. **Header.** The breadcrumb's last item is the file name without ".xlsx" (cut with an ellipsis when long), not a hand-shortened "KHSX 14.12". "⋯" holds one existing link, "Danh sách kế hoạch" (the old back link), so it is not a dead button. Rows with a plan to look at come first, then the others in file order.
9. **Type.** Table text is 14 px; "Chênh lệch" uses #8e6a00 on open lines (the mockup's orange is a little redder); a zero difference shows "0 kg" with no percent.
10. **Badges** stay pills (the mockup's are pills); corners elsewhere are 2 px.

**Decisions.** Login: the logo is in the near-black bar above the form on every page that has no sidebar (login, forgot and change password, operator), not repeated in the card. The poster `zalo_qr_poster` keeps its own printed logo and bot name (it is a sheet to print) in the new blue and greys. Panel ids are `line-ID`, the same as the old redirects' `#line-ID`; without a script the CSS `:target` shows that panel under the table, each of its three choices is its own form with its own submit button ("Giữ số in", "Dùng số tính", "Lưu số sửa"), and with `ui.js` / `plan.js` the radios and one "Lưu xác nhận" take over. A handled line stays editable, as before; only an ok line or a withdrawn file is read-only. A bug found on the way: the sidebar's `transition: width` made full-page captures squeeze it, so the transition is gone (and `ui_shots.js` now captures with a window as tall as the page).

**Pages, each opened in `evidence/ui-carbon/<page>-375.png` and `-1440.png`.**

- **Hồ sơ list** (`office`): black bar with the logo, sidebar with the blue bar on Hồ sơ, white page, title 28 px; filter fields are 40 px with square corners; blue primary, white secondary; Cần kiểm tra is the yellow pill badge, Lỗi the red one, Đang kiểm tra text with a blue dot. At 375: Menu, logo and the user name in the bar; cards of about 170 px with a full-width button.
- **Hồ sơ detail** (`office_sheets_1, 2, 3, 6`): the review grid still fills the window under the 64 px bar (the height formula now subtracts it), photo left, table right, the green Xác nhận button. At 375 the buttons are 2 per row and the photo above the table, as before.
- **Tải ảnh lên** (`office_upload`) and **operator** (`operator`): the operator frame has the bar with "Tài khoản / Đăng xuất" links in white, no sidebar. The upload card, the dashed picker, the blue "Gửi" and the cards of "Biểu mẫu đã gửi" are in the new colours. The old yellow note became the shared warning alert.
- **Biểu mẫu in** (`office_forms`): square card with the preview, blue "Mở để in".
- **Kế hoạch list** (`office_plans`): unchanged layout; blue "Tải lên", the dashed picker, the status dots, the yellow count badge, the ⋯ buttons. 375 cards are as in A3 (116-172 px).
- **Kế hoạch detail** (`office_plans_1`, 38 lines): breadcrumb, title, meta line with the green check, tabs, five tiles (8 lines to review in the warning tile), search, filter, a table with 25 rows, "Hiển thị 1–25 của 38 dòng", pager 1 2. At 375 the tiles are 2 per row and each line is a card: "sheet · row" and the badge, machine and customer, then "Tệp / Tính / Lệch".
- **Kế hoạch detail with a line open** (`office_plans_4-line-41`): the panel from the `#line-41` hash, row selected with the blue bar; at 375 the same content is a full-screen sheet with Hủy and Lưu xác nhận pinned at the foot.
- **AI** (`ai`): stat tiles with a 1 px border, the heatmap is a blue scale, the yellow "Chưa chứng minh" badge. Nothing overlaps at 375.
- **Quản lý tài khoản** (`admin_accounts`, `admin_accounts_history`): blue tabs with the underline, the yellow "Yêu cầu đặt lại MK" badge, ⋯ buttons. At 375 each account is a card.
- **Tài khoản của tôi** (`account`), **change password**, **forgot password**, **login**: the card with 1 px border, 40 px fields, blue button, the logo in the bar above. Login title unchanged; no company text anywhere.
- **QR poster** (`ai_zalo_qr-poster`): the screen bar and the sheet are in the new blue and greys; it prints as before.

**Proof.** `node scripts/ui_check.js` on `scripts/ui_seed.py` data: last line `38 page checks, 0 problems`. New checks: no radio or checkbox other than the hidden menu switch has a native look; no text under the top bar; the sidebar spans from the bar to the foot of the window; `/office/plans/4#line-41` opens its panel with Lưu xác nhận on screen, a row marked selected, and (at 375) a sheet as big as the window. Before I widened the menu select, the check failed on "Ban giám đốc" needing 104 px of 102 in the accounts menu, and on the 375 phone sheet being flagged as text under the bar; both are fixed (the second by skipping the bar check while a sheet covers it). In Chromium I also drove the page: search, status filter, 10 per page and page 2, a row click and Escape, the hash on another page, and the three choices posting through the real forms (keep 27, calculated 48,8 on 28, typed 55,5 on 29; an empty typed value is refused with the Vietnamese message). Tests: `tests/test_plan_page.py` `Carbon` (10 tests: the three forms' actions and values and the posts, a choice that does not apply is not offered, read-only panels, tiles, "—" and "từ 1/2 dòng" when a total cannot be computed, the signed difference, the overview, the Tác vụ menu, the radios, the hash), and `tests/test_ui_polish.py` (the logo-only brand on three frames, the fixed sidebar).

## PR: weight check slice 1 (013 part 2)

Branch `feat/weight-check`, from `main` at 4d4193e (v2.0.0). Spec: `weight-check-spec.md` r5 (K11-K16 over K1-K10 over C1-C7 and W1-W12), slice 1 only: no second read, no `ng`, no notification row, no bell, no Zalo, no formula editing, no Kế hoạch weight section, no `HASC_WEIGHT_TARGET`. Migration `hasc/db/migrations/015_weight_checks.sql` (`weight_checks`, `weight_formulas` with the K7 seed rows). Pure module `hasc/weight_check.py`; runner `hasc/weight_runner.py`; Hồ sơ view `hasc/web/weight_view.py`. All tests use a file-backed database, a fake clock and a fake reader: no network and no paid call. Run `PYTHONPATH=. python -m unittest -v tests.test_weight_check tests.test_weight_locks tests.test_weight_page`.

| # | Acceptance line (r5) | Proof | Result |
|---|---|---|---|
| 1 | One usable line: live target = its effective `KL/cuộn`; `ok` or `over_limit` by W5; the boundary exactly at max(1 kg, 5%) is `ok`; 1 kg floor on a light roll | `tests/test_weight_check.py` `LiveTarget.test_a1_one_usable_line_is_the_target_and_the_check_stores_its_source_and_tolerance`, `..._exactly_at_the_limit_is_ok_and_a_hundredth_over_is_over_limit` (decimal arithmetic: 5% of 74.4 is exactly 3.72), `..._a_light_roll_has_a_one_kilogram_floor_instead_of_five_percent`, `..._a_comma_decimal_in_the_cells_is_read_like_a_dot` | pass |
| 2 | K5: lines within 1% give the median and every line id; more than 1% is `no_rule/plan_conflict`; mixed usable and unusable lines; all unusable is `no_plan` with no older-file fallback; a key absent from the newest file uses the older one; R9's tests unchanged | `PlanSelection.test_a2_lines_within_one_percent_give_the_median_and_every_line_id`, `..._the_agreement_boundary_is_max_over_min_of_exactly_1_01`, `..._lines_more_than_one_percent_apart_are_a_plan_conflict_with_no_target`, `..._a_line_with_no_effective_value_or_a_zero_is_ignored_never_borrowed`, `..._a_correction_makes_an_ask_line_usable_with_the_corrected_value`, `..._a_key_with_no_usable_line_is_no_plan_and_stores_the_file_without_a_target`, `..._no_usable_line_in_the_newest_file_does_not_fall_back_to_an_older_file`, `..._a_key_absent_from_the_newest_file_uses_the_next_older_file`, `..._the_newest_file_before_the_photo_wins_and_a_plan_after_the_photo_is_never_used`, `..._the_plan_time_must_be_strictly_before_the_photo_time`, `..._the_customer_alias_map_matches_a_written_variant_like_r9`, `..._the_shared_selector_leaves_the_r9_answer_unchanged`. `git diff 4d4193e -- tests/test_plan_store.py tests/test_plan_page.py` is empty and both files pass (124 tests with `test_migration_014`). The local `main` ref in this sandbox is stale (3575015), so the base is the commit 4d4193e. | pass |
| 3 | A withdrawn file is never chosen; after a withdraw the sweep supersedes the result | `Withdrawn.test_a3_a_withdrawn_file_is_never_chosen_and_the_sweep_supersedes_the_result` (two checks kept as history), `..._a_file_that_is_not_imported_yet_is_never_chosen` | pass |
| 4 | K6: over tolerance is `over_limit`, no notification row | `NothingIsSent.test_a4_over_tolerance_is_over_limit_never_ng_and_no_notification_row_is_written` (`notifications` stays empty; the status column refuses `ng`) | pass |
| 5 | K7: live and shadow differ and the live status is unchanged; seed precedence; `bag` skipped; an injected shadow exception gives `shadow_status = error` with live written, and a later sweep repairs it | `Shadow.test_a5_live_and_shadow_can_differ_and_the_live_status_does_not_follow_the_shadow`, `..._without_a_plan_the_formula_row_is_the_shadow_target_and_live_stays_no_rule`, `..._seed_rows_are_the_standard_song_sao_and_an_inactive_t23_bag`, `..._the_most_specific_match_wins_then_lower_priority_then_lower_id`, `..._a_bag_row_is_skipped_so_the_shadow_is_no_rule_and_live_is_unchanged`, `..._a_tube_row_doubles_the_flat_weight_and_minus_one_takes_a_micron_off`, `..._a_shadow_exception_stores_error_with_the_live_result_and_a_later_sweep_repairs_it` | pass |
| 6 | K11: two connections, a check and an `apply_values` save in both lock orders; neither loses its write; a lock timeout rolls back the check only | `tests/test_weight_locks.py` `Locks.test_a6_a_check_in_progress_makes_the_save_wait_and_neither_loses_its_write` (two threads, two connections, the check holds `BEGIN IMMEDIATE` while the save waits), `..._a_save_in_progress_makes_the_check_time_out_and_only_the_check_rolls_back` (the save holds its transaction, the check's busy timeout is 150 ms, `failed = 1`, nothing written, the save commits), `..._the_check_refuses_to_run_inside_a_callers_transaction`, `..._a_failed_row_rolls_back_to_its_savepoint_and_the_other_rows_still_commit` | pass |
| 7 | K12: a crash injected before and after the finalization commit, with attempts left: each roll appears once, the sheet is never stuck in `reading` | `ReadFinalization.test_a7_a_crash_after_the_rows_are_written_but_before_the_job_is_done_leaves_nothing`, `..._a_crash_before_the_commit_leaves_nothing_and_the_rerun_writes_each_roll_once`, `..._a_crash_after_the_commit_leaves_a_finished_job_and_no_second_read` (the startup sweep then writes the checks), `..._a_crash_in_the_last_attempt_fails_the_sheet_instead_of_leaving_it_reading`, `..._an_error_while_saving_the_read_fails_the_attempt_and_leaves_no_rows`, `..._the_finalization_keeps_the_old_behaviour_for_the_job_the_sheet_and_the_read_error`, `..._a_read_commits_its_rows_then_the_check_writes_in_its_own_transaction` (a connection that raises a `BaseException` at the chosen statement or commit) | pass |
| 8 | K13: an edit of the previous row's Dài changes the next row's ditto result; an unchanged fingerprint writes nothing | `Fingerprint.test_a8_an_edit_of_the_previous_rows_dai_changes_the_next_rows_ditto_result`, `..._a_dai_carried_down_from_a_ditto_row_is_compared_with_the_row_above_as_displayed`, `..._an_unchanged_fingerprint_writes_nothing_and_an_input_change_writes_one_check`, `..._a_new_plan_line_or_a_changed_formula_row_changes_the_fingerprint`, `..._the_record_holds_every_input_and_the_fingerprint_is_its_hash`; `PureRecord.test_the_same_record_gives_the_same_fingerprint_and_result`, `..._every_input_of_the_decision_is_in_the_fingerprint` | pass |
| 9 | K14 b (amended by fix round 1): a sheet save queues its sheet in `weight_recheck` inside the save's own transaction; the website never runs a check; the worker's drain checks every row of every queued sheet, whatever its age, on each loop pass; an R8 correction is picked up by the next sweep | `tests/test_weight_page.py` `SavesCheck.test_a9_a_review_save_queues_the_sheet_and_the_drain_checks_every_row_though_it_changed_one_and_is_100_days_old`, `..._an_excel_upload_queues_the_sheet_and_the_drain_checks_every_row`, `..._a_save_that_changes_nothing_queues_nothing_and_writes_no_new_check`, `..._a_check_that_fails_after_the_save_does_not_undo_it_and_stays_queued`; `tests/test_weight_check.py` `Sweep.test_a9_an_r8_correction_is_picked_up_by_the_next_sweep_not_by_the_correction_itself`, `..._a_sheet_check_rechecks_every_row_whatever_its_age_and_the_sweep_only_the_last_45_days`, `..._the_45_day_window_is_on_the_rows_photo_time_not_the_upload_time`, `..._an_invalid_row_is_not_checked`; `tests/test_weight_locks.py` `FailureIsolation.test_a9_the_worker_sweeps_at_start_then_not_before_ten_minutes_have_passed` | pass |
| 10 | K15: daily and pellet sheets are not checked; blank customer and no photo time give `incomplete` with the reason | `Eligibility.test_a10_daily_and_pellet_sheets_are_not_checked_but_older_form_a_and_back_sheets_are`, `..._a_blank_or_flagged_customer_is_incomplete_naming_the_customer`, `..._each_missing_or_doubtful_field_is_named_and_a_bad_number_is_not_guessed`, `..._no_photo_time_when_the_row_has_no_photo_or_its_cells_point_at_different_photos`, `..._without_a_net_cell_the_other_ai_cells_give_the_photo_when_they_agree`, `..._photo_time_is_the_zalo_send_time_else_the_upload_time_never_the_sheets_latest_photo`, `..._a_zalo_photo_with_no_send_time_uses_its_receipt_time`, `..._the_check_names_the_first_problem_inputs_before_the_photo` | pass |
| 11 | K16: a Hồ sơ screenshot with `chưa kiểm`, `ok`, `over_limit`, `no_rule` (both reasons) and `incomplete`; two rows sharing a roll code show their own results | Screenshots below, built by `python scripts/weight_walkthrough.py` (seeded sheet, uvicorn, Playwright Chromium). Tests `tests/test_weight_page.py` `Display.test_a11_every_status_shows_as_text_and_a_row_with_no_check_says_chua_kiem`, `..._two_rows_sharing_a_roll_code_show_their_own_results`, `..._the_numbers_behind_a_status_are_the_target_the_source_and_the_check_time`, `..._the_worksheet_name_joins_the_source_when_two_worksheets_have_that_row`, `..._a_sheet_with_no_checks_at_all_still_says_chua_kiem_on_every_row`, `..._a_daily_sheet_row_is_never_checked_and_says_chua_kiem`, `..._a_reviewed_sheet_shows_its_checks_read_only` | pass; screenshots opened and read |
| 12 | Photo reading continues when a check fails (error logged and counted) | `FailureIsolation.test_a12_photo_reading_continues_when_a_check_fails_and_the_failure_is_logged_and_counted` (two jobs, the first check raises: both sheets `needs_review`, `failed = 1`, `written = 1`, the log names the exception type only), `..._a_sweep_that_fails_does_not_stop_the_loop_from_reading` | pass |
| e2e | The real worker loop reads a fake photo, the check is written, Hồ sơ shows it through the FastAPI test client | `tests/test_weight_page.py` `EndToEnd.test_e2e_the_real_worker_loop_reads_a_fake_photo_writes_the_check_and_hoso_shows_it` (`main(["--once"])`, a Zalo send time on the photo, a plan imported before it; no `ai_calls` row) | pass |
| F1 | Fix round 1, P1: the `hasc-web` service has no `HASC_WORKER_ENV`, so a check run there picks a different plan than the worker. A web save is checked by the worker, with the worker's alias map | `tests/test_weight_page.py` `Aliases.test_f1_a_web_save_is_checked_by_the_worker_with_the_alias_plan_not_the_one_the_website_would_pick` (an older plan under the written name 49.7 kg, a newer one filed under an alias 40 kg; a web save with no alias env checks nothing; one `Loop.step()` with the alias env set writes `over_limit` against the newer plan) | pass |
| F2 | Fix round 1, P2, K7: an exception in formula selection costs only the shadow, never the live result | `tests/test_weight_check.py` `ShadowFailure.test_f2_a_formula_selection_exception_stores_error_and_the_live_over_limit` (an injected `pick_formula` exception: live `over_limit`, `shadow_status = error`, reason `ValueError`, `failed = 0`; a later sweep repairs it), `..._an_unreadable_formula_table_stores_error_and_the_live_result` (`weight_formulas` dropped: live written, shadow `error`) | pass |
| F3 | Fix round 1, P2: a post-save check that hits the lock timeout is not lost. The queue row survives the failed drain; the next drain writes the check for a 46-day-old sheet the sweep would never reach. A committed check dequeues its row even if one row of it failed | `tests/test_weight_locks.py` `Recheck.test_f3_a_post_save_lock_timeout_keeps_the_queue_row_and_the_next_drain_checks_a_46_day_old_sheet` (a second connection takes the write lock right after the save commits and holds it past the 150 ms timeout: the save committed, one `weight_recheck` row, no new check; after release `Loop.step()` writes `over_limit` and empties the queue), `..._a_committed_check_dequeues_its_sheet_even_when_one_row_failed` (`written 1, failed 1, aborted 0`, queue empty); `tests/test_weight_page.py` `SavesCheck.test_a9_a_check_that_fails_after_the_save_does_not_undo_it_and_stays_queued` (a whole check that rolls back keeps its row; the next drain writes both checks) | pass |

### Screenshots (acceptance 11)

Made-up customers and plan (`scripts/weight_walkthrough.py`, `scripts/weight_shots.js`). One sheet, ten rolls plus one added after the check ran: OK, vượt ngưỡng · chưa đọc lại, OK (two lines agree, same roll code "2" as the roll above), không kiểm được: kế hoạch lệch nhau, không kiểm được: chưa có kế hoạch (twice: lines with no effective value, and no line at all), chưa kiểm được: thiếu Sau trừ bì, chưa kiểm được: không rõ ảnh, chưa kiểm được: Dài có thể là dấu chép xuống, chưa kiểm.

- [Hồ sơ detail, 1280 px](evidence/weight-check/hoso-1280.png), [390 px](evidence/weight-check/hoso-390.png)
- [A status opened on click, 1280 px](evidence/weight-check/hoso-popover-1280.png), [on tap, 390 px](evidence/weight-check/hoso-popover-390.png)

Seen and kept: the status column is the first column after `#`, not pinned (a third pinned column would fill a 390 px screen); status text wraps to two lines at 11 rem; the numbers open as a small card that stays inside the viewport (the script fails if it does not). Nothing looked broken.

### UI work (ui-work skill)

No new design direction: the column uses the page's `status` text (`_badges.html` `text`, the 16 px progress-circle icon in the tone colour plus words, never colour alone), the review table and `--shadow-popover`. Only the `ok` text is green; `over_limit` is the half circle (waits for a second read); `no_rule` is neutral dashed; `incomplete` is warning-coloured dashed (somebody can complete the data); `chưa kiểm` is the empty circle. A badge is not used (K16: a badge only for `ng`, which slice 1 never writes). `ui-ux-pro-max` was not run: the brief says to match the existing office pages. `~/Projects/agent-stack/LysOmarchy/design/taste.md` and `carbon-interaction.md` do not exist in this sandbox, so the direction is UNPROVEN against Lystiger's taste file and the Carbon interaction notes. The status is a borderless text button that opens its numbers (a disclosure, not an action), with hover, focus-visible and tap states.

### Choices the spec left open

- Order of an `incomplete` reason: customer, Dày, Rộng, Dài, Sau trừ bì (a field flagged `unreadable`, `doubt` or `disputed`, blank, or not one positive number), then the ditto rule, then `no_photo_time`. A row with a bad field and no photo says the field.
- `length_ditto` (C2): a Dài of exactly 11 under a row whose displayed Dài is a different number. A third row that carries the 11 down from that row is compared with the 11 above it, so it is not flagged (taken literally from "when the row above carries a different Dài").
- The unit of Dài is used as written, in metres, as the spec's formulas are (`Dày × Rộng × density × Dài × 1e-6`, plan rate `× Dài`). Still UNPROVEN (Q7); it affects only the shadow.
- A matching `bag` formula row is not skipped for the next row: the shadow is `no_rule` with reason `bag_needs_hong`, so a bag film is never given a flat-film target. The seed bag row is inactive anyway.
- Formula match: a product word is a folded substring of `film_type`; a customer is the folded standard name from the alias map; machines are a comma list. `effective_from` is compared with the check time. Tolerance is the constants 5% and 1 kg in `weight_check.DEFAULT_TOLERANCE` (source `default`); the formula's own tolerance is used for its shadow only.
- A row's current check is its newest by id; there is no `superseded` column. `weight_formulas` has a `version` but no `updated_by`, `updated_at` or history table: they come with the editing UI (slice 3), and a column naming a user would also have to join `USER_REFERENCES` (`test_every_reference_to_users_counts_as_use`).
- One `BEGIN IMMEDIATE` per sheet, a savepoint per row: one bad row is counted and left without a new check, the rest commit. A lock timeout or an error in the sheet rolls back the whole sheet's check. K1's "one transaction per check" holds per row.
- The check never raises to its caller: failures are logged (exception type only, since a message can hold a name) and returned as `Counts`; the worker adds them up and prints a line when a sweep wrote or failed anything. There is no stored failure counter.
- The sweep's SQL prefilter keeps sheets with a photo uploaded in the last 45 days (a superset, since a photo is filed after it was sent); the exact test is on each row's own photo time. A row with no photo time passes the prefilter and gets `incomplete`.
- K12 also catches an exception during finalization (not a crash): the attempt fails with "saving the read failed: <type>", so the job is requeued or failed and the sheet is not left `reading`. Before, such an exception ended the worker loop.
- K14 b as amended: the website queues, the worker checks. `weight_recheck` is keyed by sheet, so two saves before a drain make one row; `requested_at` is the newer save's time, and the drain deletes a row only if `requested_at` is still the value it read, so a save that lands during a check keeps its row. The drain runs once per worker loop pass, before reading the next photo, and has no 45-day limit. A queue row is deleted when the sheet's check transaction committed, even if one row inside it failed (logged and counted; the 45-day sweep retries recent sheets). It is kept when the whole check rolled back or never started (lock timeout, the connection inside a transaction, F3): `Counts.aborted` tells the two apart. A sheet that is not checkable (daily, pellet) is dequeued with nothing written. F2 scope: formula selection only runs for a row whose inputs are usable. When it fails (or `weight_formulas` cannot be read), that row's shadow is `error` outright, with the exception type as its reason, and its live result is written as usual; a row with an input problem never reaches formula selection and keeps its shadow as before.
- Source text: `KHSX 12.11 · dòng 12` (the file name loses `.xlsx`; a name that does not start with KHSX gets the word in front), `KHSX 12.11 · 2 dòng`, and the worksheet name joins the one-line form when two worksheets of the file have that row number.
- `tests/test_migration_014.py` now applies migrations up to 014 only, so it stays about 014 once 015 exists. R9's tests were not edited.
- The sandbox had no Python dependencies: `python3 -m venv ~/.venv` and `pip install -r requirements.txt` (pinned versions) were run to run the checks.

### Vietnamese texts written by DEV (the spec gives only `chưa kiểm`, `vượt ngưỡng · chưa đọc lại`, `chưa kiểm được: không rõ ảnh`, the word `ok` and the `KHSX <file> · dòng <n>` forms)

- Status labels: "OK", "không kiểm được: kế hoạch lệch nhau", "không kiểm được: chưa có kế hoạch", "chưa kiểm được: thiếu <Dày | Rộng | Dài | Sau trừ bì | khách hàng>", "chưa kiểm được: Dài có thể là dấu chép xuống". Column heading "Kiểm tra trọng lượng".
- Numbers card: "Mục tiêu 74,4 kg · thực tế 68 kg (−6,40 kg, −8,6%)", "Ngưỡng: 5% hoặc 1 kg, lấy số lớn hơn", "Kiểm lúc 14/12/2026 16:00". Seed formula name "Màng chuẩn".

### UNPROVEN

- The share of real rolls that get a live target (spec W1: measured on the PC, not here); the live `KL/cuộn` effective values after R8 edits.
- Dài as metres against Chạy số mét (Q7); the shadow target may run 1-2% high.
- The sweep's cost on the real database (45 days of rows, one transaction per sheet): tested with a handful of sheets only.
- A save and the worker's check or drain on the same sheet at once on the PC: tested with two connections in one process. The website no longer runs a check.

### Check result

Sandbox, on the tree of the commit before this one (all code and tests; only EVIDENCE.md changed after): `./scripts/check` ended `==> All checks passed successfully.` (import boundaries `Ran 6 tests` OK; full suite `Ran 1189 tests in 845.819s` OK; scorer `Ran 22 tests` OK). The 1189 include 72 new weight tests (`test_weight_check` 46, `test_weight_locks` 14, `test_weight_page` 12) and the three upgrade tests that list the applied migrations now expect `015_weight_checks.sql`. A first full run before that fix had four failures, all from migration 015 being new: the three migration lists and `test_every_reference_to_users_counts_as_use` (fixed by dropping `weight_formulas.updated_by`). Host run: not done here (orchestrator).

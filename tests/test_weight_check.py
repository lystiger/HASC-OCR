"""Weight check, slice 1 (decision 013 part 2, spec r5): the live and shadow target, the rule, the stored record.

Acceptance lines 1-5 and 8-10 of "Slice 1 acceptance (r5)", each test named for its line (`test_a<line>_...`). A
file-backed database, a fake clock, made-up plans and rolls: no network and no paid call. Lines 6, 7 and 12 are in
`test_weight_locks.py`, line 11 in `test_weight_page.py`.
"""
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from hasc import plan_targets, weight_check, weight_runner
from hasc.db import create_user
from tests.weight_kit import NOW, PLAN_TIME, SENT, UTC, WeightDb, plan_came_later


class LiveTarget(WeightDb):
    """Acceptance 1: one usable line gives the target; W5 decides ok or over_limit."""

    def test_a1_one_usable_line_is_the_target_and_the_check_stores_its_source_and_tolerance(self):
        _, (line,) = self.plan({"kl": 49.7})
        sheet, (row,) = self.sheet({"net_kg": "49.7"})
        self.assertEqual(self.check(sheet).written, 1)
        check = self.current(row)
        self.assertEqual((check["status"], check["target_kg"], check["source"]), ("ok", 49.7, f"plan:{line}"))
        self.assertEqual((check["tolerance_pct"], check["tolerance_floor_kg"], check["tolerance_source"]),
                         (5.0, 1.0, "default"))
        self.assertEqual((check["diff_kg"], json.loads(check["plan_line_ids"]), check["plan_product_codes"]),
                         (0.0, [line], "CT101"))

    def test_a1_exactly_at_the_limit_is_ok_and_a_hundredth_over_is_over_limit(self):
        cases = [("A", 100, "105", "ok"), ("B", 100, "105.01", "over_limit"), ("C", 100, "95", "ok"),
                 ("D", 100, "94.99", "over_limit"),
                 # 5% of 74.4 is 3.72; 78.12 - 74.4 is 3.72 in decimal but not in binary floating point
                 ("E", 74.4, "78.12", "ok"), ("F", 74.4, "78.13", "over_limit"), ("G", 74.4, "70.68", "ok"),
                 ("H", 74.4, "70.67", "over_limit")]
        self.plan(*({"customer": name, "kl": kl} for name, kl, _, _ in cases))
        sheet, rows = self.sheet(*({"customer": name, "net_kg": net} for name, _, net, _ in cases))
        self.check(sheet)
        for (name, _, net, expected), row in zip(cases, rows):
            with self.subTest(name, net=net):
                self.assertEqual(self.current(row)["status"], expected)

    def test_a1_a_light_roll_has_a_one_kilogram_floor_instead_of_five_percent(self):
        cases = [("A", 10, "11", "ok"), ("B", 10, "11.01", "over_limit"), ("C", 10, "9", "ok"),
                 ("D", 10, "8.99", "over_limit"),
                 ("E", 20, "21", "ok"),  # 5% of 20 is exactly the floor
                 ("F", 30, "31.5", "ok"), ("G", 30, "31.51", "over_limit")]  # 5% of 30 is 1.5, above the floor
        self.plan(*({"customer": name, "kl": kl} for name, kl, _, _ in cases))
        sheet, rows = self.sheet(*({"customer": name, "net_kg": net} for name, _, net, _ in cases))
        self.check(sheet)
        for (name, _, net, expected), row in zip(cases, rows):
            with self.subTest(name, net=net):
                self.assertEqual(self.current(row)["status"], expected)

    def test_a1_a_comma_decimal_in_the_cells_is_read_like_a_dot(self):
        self.plan({"kl": 49.7})
        sheet, (row,) = self.sheet({"net_kg": "49,7", "thickness_mic": "45,0"})
        self.check(sheet)
        self.assertEqual(self.current(row)["status"], "ok")


class PlanSelection(WeightDb):
    """Acceptance 2 (K5): several lines, conflict, unusable lines, older files."""

    def test_a2_lines_within_one_percent_give_the_median_and_every_line_id(self):
        _, ids = self.plan({"kl": 49.7}, {"kl": 49.9}, {"kl": 49.8})
        sheet, (row,) = self.sheet({"net_kg": "49.8"})
        self.check(sheet)
        check = self.current(row)
        self.assertEqual((check["status"], check["target_kg"]), ("ok", 49.8))
        self.assertEqual((check["source"], json.loads(check["plan_line_ids"])), ("plan:" + ",".join(map(str, ids)), ids))

    def test_a2_the_agreement_boundary_is_max_over_min_of_exactly_1_01(self):
        self.plan({"customer": "AT", "kl": 100}, {"customer": "AT", "kl": 101},
                  {"customer": "OVER", "kl": 100}, {"customer": "OVER", "kl": 101.01})
        sheet, (at, over) = self.sheet({"customer": "AT", "net_kg": "100.5"}, {"customer": "OVER", "net_kg": "100"})
        self.check(sheet)
        self.assertEqual((self.current(at)["status"], self.current(at)["target_kg"]), ("ok", 100.5))
        self.assertEqual((self.current(over)["status"], self.current(over)["reason"]), ("no_rule", "plan_conflict"))

    def test_a2_lines_more_than_one_percent_apart_are_a_plan_conflict_with_no_target(self):
        file_id, ids = self.plan({"kl": 49.7}, {"kl": 50.5})
        sheet, (row,) = self.sheet({"net_kg": "49.7"})
        self.check(sheet)
        check = self.current(row)
        self.assertEqual((check["status"], check["reason"], check["target_kg"], check["source"]),
                         ("no_rule", "plan_conflict", None, None))
        self.assertEqual((check["plan_file_id"], json.loads(check["plan_line_ids"])), (file_id, ids))

    def test_a2_a_line_with_no_effective_value_or_a_zero_is_ignored_never_borrowed(self):
        _, (usable, asked, zero) = self.plan({"kl": 49.7}, {"kl": 80, "check": "ask"}, {"kl": 0})
        sheet, (row,) = self.sheet({"net_kg": "49.7"})
        self.check(sheet)
        check = self.current(row)
        self.assertEqual((check["status"], check["source"]), ("ok", f"plan:{usable}"))
        self.assertEqual(json.loads(check["plan_line_ids"]), [usable])

    def test_a2_a_correction_makes_an_ask_line_usable_with_the_corrected_value(self):
        _, (asked,) = self.plan({"kl": 80, "check": "ask"})
        user = create_user(self.conn, "office", "x", "employee")
        sheet, (row,) = self.sheet({"net_kg": "49.7"})
        self.check(sheet)
        self.assertEqual(self.current(row)["reason"], "no_plan")
        plan_targets.correct(self.conn, asked, 1, user, NOW, "49,7")
        self.check(sheet)
        self.assertEqual((self.current(row)["status"], self.current(row)["target_kg"]), ("ok", 49.7))

    def test_a2_a_key_with_no_usable_line_is_no_plan_and_stores_the_file_without_a_target(self):
        file_id, _ = self.plan({"kl": 80, "check": "ask"}, {"kl": None})
        sheet, (row,) = self.sheet({"net_kg": "49.7"})
        self.check(sheet)
        check = self.current(row)
        self.assertEqual((check["status"], check["reason"], check["target_kg"], check["plan_file_id"]),
                         ("no_rule", "no_plan", None, file_id))

    def test_a2_no_usable_line_in_the_newest_file_does_not_fall_back_to_an_older_file(self):
        self.plan({"kl": 49.7}, plan_time=PLAN_TIME - timedelta(days=3))
        newer, _ = self.plan({"kl": 80, "check": "ask"})
        sheet, (row,) = self.sheet({"net_kg": "49.7"})
        self.check(sheet)
        check = self.current(row)
        self.assertEqual((check["status"], check["reason"], check["plan_file_id"]), ("no_rule", "no_plan", newer))

    def test_a2_a_key_absent_from_the_newest_file_uses_the_next_older_file(self):
        older, (line,) = self.plan({"kl": 49.7}, plan_time=PLAN_TIME - timedelta(days=3))
        self.plan({"customer": "OTHER", "kl": 70})
        sheet, (row,) = self.sheet({"net_kg": "49.7"})
        self.check(sheet)
        check = self.current(row)
        self.assertEqual((check["status"], check["plan_file_id"], check["source"]), ("ok", older, f"plan:{line}"))

    def test_a2_the_newest_file_before_the_photo_wins_and_a_plan_after_the_photo_is_never_used(self):
        self.plan({"kl": 49.7}, plan_time=PLAN_TIME - timedelta(days=3))
        newest, (line,) = self.plan({"kl": 52}, plan_time=PLAN_TIME)
        self.plan({"kl": 30}, plan_time=SENT + timedelta(minutes=1))  # made after the photo was sent
        sheet, (row,) = self.sheet({"net_kg": "52"})
        self.check(sheet)
        self.assertEqual((self.current(row)["plan_file_id"], self.current(row)["status"]), (newest, "ok"))

    def test_a2_the_plan_time_must_be_strictly_before_the_photo_time(self):
        # v2.1.3 R2.1: a plan at the photo time is not "before"; it is the later plan a row with none falls back to
        self.plan({"kl": 52}, plan_time=SENT)
        sheet, (row,) = self.sheet({"net_kg": "52"})
        self.check(sheet)
        self.assertEqual((self.current(row)["status"], plan_came_later(self.current(row))), ("ok", True))

    def test_a2_the_customer_alias_map_matches_a_written_variant_like_r9(self):
        _, (line,) = self.plan({"customer": "Acme Co", "kl": 49.7})
        sheet, (row,) = self.sheet({"customer": "ACME", "net_kg": "49.7"})
        weight_runner.check_sheet(self.conn, sheet, NOW, aliases={"acme": "Acme Co", "acme co": "Acme Co"})
        self.assertEqual((self.current(row)["status"], self.current(row)["source"]), ("ok", f"plan:{line}"))

    def test_a2_the_shared_selector_leaves_the_r9_answer_unchanged(self):
        file_id, (first, second) = self.plan({"kl": 49.7}, {"kl": 49.7})
        found = plan_targets.current_plan_line(self.conn, "ACME", 45, 1200, NOW, {})
        self.assertEqual((found.line_id, found.file_id, found.target), (first, file_id, 49.7))
        self.conn.execute("UPDATE plan_lines SET kl = 80 WHERE id = ?", (second,))
        self.assertEqual(plan_targets.current_plan_line(self.conn, "ACME", 45, 1200, NOW, {}),
                         plan_targets.Conflict(file_id, (first, second)))  # R9: any difference is a conflict


class Withdrawn(WeightDb):
    def test_a3_a_withdrawn_file_is_never_chosen_and_the_sweep_supersedes_the_result(self):
        older, (old_line,) = self.plan({"kl": 49.7}, plan_time=PLAN_TIME - timedelta(days=2))
        newer, (new_line,) = self.plan({"kl": 60})
        sheet, (row,) = self.sheet({"net_kg": "49.7"})
        self.check(sheet)
        self.assertEqual((self.current(row)["status"], self.current(row)["plan_file_id"]), ("over_limit", newer))
        self.conn.execute("UPDATE plan_files SET status = 'withdrawn' WHERE id = ?", (newer,))
        self.conn.commit()
        self.assertEqual(self.current(row)["plan_file_id"], newer)  # nothing rechecks it by itself (K14 c)
        weight_runner.sweep(self.conn, NOW + timedelta(minutes=10), aliases={})
        after = self.current(row)
        self.assertEqual((after["status"], after["plan_file_id"], after["source"]), ("ok", older, f"plan:{old_line}"))
        self.assertEqual([c["plan_file_id"] for c in self.checks(row)], [newer, older])  # the history is kept

    def test_a3_a_file_that_is_not_imported_yet_is_never_chosen(self):
        self.plan({"kl": 49.7}, status="importing")
        sheet, (row,) = self.sheet({"net_kg": "49.7"})
        self.check(sheet)
        self.assertEqual(self.current(row)["reason"], "no_plan")


class NothingIsSent(WeightDb):
    def test_a4_over_tolerance_is_over_limit_never_ng_and_no_notification_row_is_written(self):
        self.plan({"kl": 49.7})
        sheet, (row,) = self.sheet({"net_kg": "40"})
        tables = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.check(sheet)
        check = self.current(row)
        self.assertEqual((check["status"], check["diff_kg"]), ("over_limit", -9.7))
        self.assertAlmostEqual(check["diff_pct"], -19.5171, places=3)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM notifications").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM events WHERE action LIKE '%ng%'").fetchone()[0], 0)
        self.assertNotIn("ng", {c["status"] for c in self.conn.execute("SELECT status FROM weight_checks")})
        self.assertEqual(tables & {"weight_checks", "weight_formulas"}, {"weight_checks", "weight_formulas"})
        with self.assertRaises(Exception):  # the table itself has no `ng` in its vocabulary
            self.conn.execute("UPDATE weight_checks SET status = 'ng'")


class Shadow(WeightDb):
    def test_a5_live_and_shadow_take_the_same_plan_rate_times_dai_and_each_keeps_its_own_source(self):
        _, (line,) = self.plan({"kl": 49.7, "metres": 1000})
        sheet, (row,) = self.sheet({"net_kg": "24.9", "length_mm": "500"})
        self.check(sheet)
        check = self.current(row)
        self.assertEqual((check["status"], check["source"]), ("ok", f"plan:{line}"))
        self.assertAlmostEqual(check["target_kg"], 49.7 / 1000 * 500, places=6)
        self.assertEqual((check["shadow_status"], check["shadow_source"]), ("ok", f"plan_rate:{line}"))
        self.assertAlmostEqual(check["shadow_target"], check["target_kg"], places=6)

    def test_a5_without_a_plan_the_formula_row_is_the_shadow_target_and_live_stays_no_rule(self):
        sheet, (std, song) = self.sheet({"customer": "OTHER", "net_kg": "49.7"},
                                        {"customer": "Song Sao", "thickness_mic": "30", "width_mm": "1000",
                                         "net_kg": "27.9"})
        self.check(sheet)
        standard = self.current(std)
        self.assertEqual((standard["status"], standard["reason"], standard["shadow_source"], standard["shadow_status"]),
                         ("no_rule", "no_plan", "formula:1", "ok"))
        self.assertAlmostEqual(standard["shadow_target"], 45 * 1200 * 0.92 * 1000 * 1e-6, places=6)
        self.assertEqual((self.current(song)["shadow_source"], self.current(song)["shadow_status"]),
                         ("formula:2", "ok"))
        self.assertAlmostEqual(self.current(song)["shadow_target"], 27.9, places=6)

    def test_a5_seed_rows_are_the_standard_song_sao_and_an_inactive_t23_bag(self):
        rows = self.conn.execute("SELECT * FROM weight_formulas ORDER BY id").fetchall()
        self.assertEqual([(r["name"], r["shape"], r["density"], r["minus_one"], r["active"], r["priority"]) for r in rows],
                         [("Màng chuẩn", "flat", 0.92, 0, 1, 1000), ("Song Sao", "flat", 0.93, 0, 1, 100),
                          ("T2,3", "bag", 0.925, 1, 0, 100)])
        self.assertEqual([(r["match_product"], r["match_customer"], r["match_machine"]) for r in rows],
                         [("", "", ""), ("", "Song Sao", ""), ("", "", "T2,T3")])

    def test_a5_the_most_specific_match_wins_then_lower_priority_then_lower_id(self):
        def formula(id, product="", customer="", machine="", priority=100, active=1, effective_from=None):
            return {"id": id, "version": 1, "shape": "flat", "density": 0.92, "minus_one": 0, "multiplier": 1.0,
                    "tolerance_pct": None, "match_product": product, "match_customer": customer,
                    "match_machine": machine, "priority": priority, "active": active, "effective_from": effective_from}

        rows = [formula(1, priority=1000), formula(2, customer="Song Sao"), formula(3, product="HCK"),
                formula(4, product="túi", customer="Song Sao"), formula(5, product="HCK", priority=50)]
        pick = lambda film, customer, machine="T1": (weight_check.pick_formula(rows, film, customer, machine, NOW) or {}).get("id")
        self.assertEqual(pick("PE trong", "ACME"), 1)  # only the empty match fits
        self.assertEqual(pick("PE trong", "SONG SAO"), 2)  # customer, case folded
        self.assertEqual(pick("HCK túi chè", "ACME"), 5)  # same specificity as row 3, lower priority
        self.assertEqual(pick("hck TUI che", "Song Sao"), 4)  # two fields beat one; accents and case folded
        self.assertEqual(pick("PE", "Song Sao", "T9"), 2)
        self.assertIsNone(weight_check.pick_formula([formula(6, active=0)], "PE", "ACME", "T1", NOW))
        self.assertIsNone(weight_check.pick_formula([formula(7, effective_from=(NOW + timedelta(days=1)).isoformat())],
                                                    "PE", "ACME", "T1", NOW))
        self.assertEqual(weight_check.pick_formula([formula(9), formula(8)], "PE", "ACME", "T1", NOW)["id"], 8)

    def test_a5_a_bag_row_is_skipped_so_the_shadow_is_no_rule_and_live_is_unchanged(self):
        self.conn.execute("UPDATE weight_formulas SET active = 1 WHERE name = 'T2,3'")
        self.conn.commit()
        self.plan({"kl": 49.7})
        sheet, (row,) = self.sheet({"net_kg": "49.7", "machine": "T2", "length_mm": None}, machine="T2")
        self.set_cell(row, "length_mm", "1000")
        self.conn.execute("UPDATE plan_lines SET metres = NULL")  # no plan rate, so the formula row is next
        self.conn.commit()
        self.check(sheet)
        check = self.current(row)
        self.assertEqual((check["status"], check["reason"], check["shadow_status"], check["shadow_reason"],
                          check["shadow_target"]), ("no_rule", "plan_no_metres", "no_rule", "bag_needs_hong", None))

    def test_a5_a_tube_row_doubles_the_flat_weight_and_minus_one_takes_a_micron_off(self):
        rows = [{"id": 1, "version": 1, "shape": "tube", "density": "0.92", "minus_one": 1, "multiplier": "1.0",
                 "tolerance_pct": None}]
        record = weight_check.build_record(
            cells={f: {"value": v, "flag": "none"} for f, v in (("customer", "A"), ("thickness_mic", "45"),
                                                                ("width_mm", "1200"), ("length_mm", "1000"),
                                                                ("net_kg", "97.3"))},
            film_type="x", machine="T1", prev_length=None, customer_canon="A",
            photo={"id": 1, "time": NOW.isoformat(), "problem": None}, plan=None, formula=rows[0])
        result = weight_check.compute(record)
        self.assertAlmostEqual(float(result.shadow_target), 2 * 44 * 1200 * 0.92 * 1000 * 1e-6, places=6)
        self.assertEqual(result.shadow_status, "ok")

    def test_a5_a_shadow_exception_stores_error_with_the_live_result_and_a_later_sweep_repairs_it(self):
        _, (line,) = self.plan({"kl": 49.7})
        sheet, (row,) = self.sheet({"net_kg": "49.7"})
        with mock.patch.object(weight_check, "_shadow", side_effect=ZeroDivisionError("boom")):
            self.assertEqual(self.check(sheet).written, 1)
            first = self.current(row)
            self.assertEqual((first["status"], first["target_kg"], first["shadow_status"], first["shadow_reason"]),
                             ("ok", 49.7, "error", "ZeroDivisionError"))
            self.assertEqual(weight_runner.sweep(self.conn, NOW + timedelta(minutes=10), aliases={}).written, 0)
            self.assertEqual(len(self.checks(row)), 1)  # still failing the same way: nothing new to write
        self.assertEqual(weight_runner.sweep(self.conn, NOW + timedelta(minutes=20), aliases={}).written, 1)
        repaired = self.current(row)
        self.assertEqual((repaired["status"], repaired["shadow_status"], repaired["fingerprint"]),
                         ("ok", "ok", first["fingerprint"]))  # same inputs, a different result
        self.assertEqual(len(self.checks(row)), 2)
        self.assertEqual(weight_runner.sweep(self.conn, NOW + timedelta(minutes=30), aliases={}).written, 0)


class ShadowFailure(WeightDb):
    """F2 (K7): a failure on the shadow side, formula selection included, never costs the live result."""

    def test_f2_a_formula_selection_exception_stores_error_and_the_live_over_limit(self):
        self.plan({"kl": 49.7})
        sheet, (row,) = self.sheet({"net_kg": "40"})
        with mock.patch.object(weight_check, "pick_formula", side_effect=ValueError("boom")):
            counts = self.check(sheet)
        self.assertEqual((counts.written, counts.failed), (1, 0))
        found = self.current(row)
        self.assertEqual((found["status"], found["target_kg"], found["shadow_status"], found["shadow_reason"]),
                         ("over_limit", 49.7, "error", "ValueError"))
        self.assertEqual(weight_runner.sweep(self.conn, NOW + timedelta(minutes=10), aliases={}).written, 1)
        self.assertNotEqual(self.current(row)["shadow_status"], "error")  # a later sweep repairs it

    def test_f2_an_unreadable_formula_table_stores_error_and_the_live_result(self):
        self.plan({"kl": 49.7})
        sheet, (row,) = self.sheet({"net_kg": "40"})
        self.conn.execute("DROP TABLE weight_formulas")
        self.conn.commit()
        self.assertEqual(self.check(sheet).written, 1)
        found = self.current(row)
        self.assertEqual((found["status"], found["shadow_status"], found["shadow_reason"]),
                         ("over_limit", "error", "OperationalError"))


    def test_f5_a_shadow_error_on_an_unchanged_fingerprint_is_stored(self):
        """TEST r2 F5: a shadow error after a good shadow is a changed result, not a duplicate."""
        self.plan({"kl": 49.7})
        sheet, (row,) = self.sheet({"net_kg": "40"})
        self.conn.execute("UPDATE weight_formulas SET active = 0")  # no formula: the fingerprint has none to lose
        self.conn.commit()
        self.check(sheet)
        self.assertNotEqual(self.current(row)["shadow_status"], "error")
        with mock.patch.object(weight_check, "pick_formula", side_effect=ValueError("boom")):
            self.assertEqual(self.check(sheet).written, 1)
        found = self.current(row)
        self.assertEqual((found["status"], found["shadow_status"]), ("over_limit", "error"))

class Fingerprint(WeightDb):
    def test_a8_an_edit_of_the_previous_rows_dai_changes_the_next_rows_ditto_result(self):
        self.plan({"kl": 49.7})
        sheet, (first, second) = self.sheet({"length_mm": "1000"}, {"length_mm": "11", "net_kg": "0.5"})
        self.check(sheet)
        ditto = self.current(second)
        self.assertEqual((ditto["status"], ditto["reason"]), ("incomplete", "length_ditto"))
        self.set_cell(first, "length_mm", "11")  # the row above now reads 11 as well: nothing differs, so 11 stands
        self.check(sheet)
        self.assertEqual(self.current(second)["status"], "ok")
        self.assertEqual(len(self.checks(second)), 2)
        self.assertNotEqual(self.checks(second)[0]["fingerprint"], self.checks(second)[1]["fingerprint"])

    def test_a8_a_dai_carried_down_from_a_ditto_row_is_compared_with_the_row_above_as_displayed(self):
        self.plan({"kl": 49.7})
        sheet, (first, second, third) = self.sheet({"length_mm": "1000"}, {"length_mm": "11", "net_kg": "0.5"},
                                                    {"length_mm": None, "net_kg": "0.5"})
        self.check(sheet)
        self.assertEqual(self.current(second)["reason"], "length_ditto")
        # C2 flags a Dài of 11 only when the row above shows a different Dài; row 3 shows 11 under row 2's 11
        self.assertEqual(self.current(third)["status"], "ok")
        self.assertEqual(json.loads(self.current(third)["inputs"])["prev_length"], "11")

    def test_a8_an_unchanged_fingerprint_writes_nothing_and_an_input_change_writes_one_check(self):
        self.plan({"kl": 49.7})
        sheet, (row, other) = self.sheet({}, {"customer": "OTHER"})
        self.assertEqual(self.check(sheet).written, 2)
        before = self.count_checks()
        again = self.check(sheet)
        self.assertEqual((again.written, again.unchanged, self.count_checks()), (0, 2, before))
        self.set_cell(row, "gross_kg", "99")  # not an input of the decision
        self.assertEqual(self.check(sheet).written, 0)
        self.set_cell(row, "net_kg", "48")
        again = self.check(sheet)
        self.assertEqual((again.written, again.unchanged), (1, 1))
        self.assertEqual(len(self.checks(row)), 2)
        self.assertEqual(self.checks(row)[0]["net_kg"], 49.7)  # the history keeps what the old check read

    def test_a8_a_new_plan_line_or_a_changed_formula_row_changes_the_fingerprint(self):
        sheet, (row,) = self.sheet({"customer": "OTHER"})
        self.check(sheet)
        self.plan({"customer": "OTHER", "kl": 49.7})
        self.assertEqual(self.check(sheet).written, 1)
        self.conn.execute("UPDATE weight_formulas SET density = 0.95, version = 2 WHERE id = 1")
        self.conn.commit()
        self.assertEqual(self.check(sheet).written, 1)
        self.assertEqual(self.current(row)["status"], "ok")

    def test_a8_the_record_holds_every_input_and_the_fingerprint_is_its_hash(self):
        self.plan({"kl": 49.7})
        sheet, (row,) = self.sheet({"film_type": "HCK túi"})
        self.check(sheet)
        check = self.current(row)
        record = json.loads(check["inputs"])
        self.assertEqual(weight_check.fingerprint(record), check["fingerprint"])
        self.assertEqual(set(record), {"v", "cells", "prev_length", "film_type", "machine", "customer_canon", "photo",
                                       "plan", "kg_per_m", "formula", "tolerance"})
        self.assertEqual((record["film_type"], record["machine"], record["formula"]["id"], record["v"]),
                         ("HCK túi", "T1", 1, weight_check.CHECK_VERSION))
        self.assertEqual(record["photo"]["time"], SENT.isoformat())
        self.assertEqual([(l["kl"], l["version"]) for l in record["plan"]["lines"]], [(49.7, 1)])


class Sweep(WeightDb):
    def test_a9_an_r8_correction_is_picked_up_by_the_next_sweep_not_by_the_correction_itself(self):
        _, (line,) = self.plan({"kl": 80, "check": "ask"})
        user = create_user(self.conn, "office", "x", "employee")
        sheet, (row,) = self.sheet({"net_kg": "49.7"})
        self.check(sheet)
        self.assertEqual(self.current(row)["reason"], "no_plan")
        plan_targets.correct(self.conn, line, 1, user, NOW, "49,7")
        self.assertEqual(self.current(row)["reason"], "no_plan")  # K14 c: no targeted recheck
        counts = weight_runner.sweep(self.conn, NOW + timedelta(minutes=10), aliases={})
        self.assertEqual((counts.written, counts.unchanged), (1, 0))
        self.assertEqual((self.current(row)["status"], self.current(row)["target_kg"]), ("ok", 49.7))

    def test_a9_a_sheet_check_rechecks_every_row_whatever_its_age_and_the_sweep_only_the_last_45_days(self):
        self.plan({"kl": 49.7}, plan_time=SENT - timedelta(days=200))
        old_sent = NOW - timedelta(days=100)
        old_sheet, (old_row,) = self.sheet({}, sent=old_sent, shift=2)
        new_sheet, (new_row,) = self.sheet({}, shift=1)
        counts = weight_runner.sweep(self.conn, NOW, aliases={})
        self.assertEqual(counts.written, 1)
        self.assertIsNone(self.current(old_row))  # older than 45 days: never checked automatically
        self.assertIsNotNone(self.current(new_row))
        self.check(old_sheet)  # a read or an office save checks the sheet whatever its age
        self.assertEqual(self.current(old_row)["status"], "ok")

    def test_a9_the_45_day_window_is_on_the_rows_photo_time_not_the_upload_time(self):
        self.plan({"kl": 49.7}, plan_time=SENT - timedelta(days=200))
        sent = NOW - timedelta(days=46)  # sent 46 days ago, filed yesterday
        sheet, (row,) = self.sheet({}, sent=sent, uploaded=NOW - timedelta(days=1))
        self.assertEqual(weight_runner.sweep(self.conn, NOW, aliases={}).skipped, 1)
        self.assertIsNone(self.current(row))
        edge = NOW - timedelta(days=45)
        sheet2, (row2,) = self.sheet({}, sent=edge + timedelta(minutes=1), shift=2)
        weight_runner.sweep(self.conn, NOW, aliases={})
        self.assertIsNotNone(self.current(row2))

    def test_a9_an_invalid_row_is_not_checked(self):
        self.plan({"kl": 49.7})
        sheet, (row, gone) = self.sheet({}, {})
        self.conn.execute("UPDATE rows SET invalid = 1 WHERE id = ?", (gone,))
        self.conn.commit()
        self.check(sheet)
        self.assertEqual((self.current(row) is not None, self.current(gone)), (True, None))


class Eligibility(WeightDb):
    def test_a10_daily_and_pellet_sheets_are_not_checked_but_older_form_a_and_back_sheets_are(self):
        self.plan({"kl": 49.7})
        checked = {}
        for page, layout in enumerate(("daily", "pellet", "other", None, "form_a", "back"), start=1):
            checked[layout] = self.sheet({}, layout=layout, page_no=page)
        for layout, (sheet, _) in checked.items():
            self.check(sheet)
        got = {layout: self.current(rows[0]) is not None for layout, (_, rows) in checked.items()}
        self.assertEqual(got, {"daily": False, "pellet": False, "other": False, None: True, "form_a": True,
                               "back": True})
        self.assertEqual(weight_runner.sweep(self.conn, NOW, aliases={}).written, 0)  # nothing new, still no daily rows
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM weight_checks").fetchone()[0], 3)

    def test_a10_a_blank_or_flagged_customer_is_incomplete_naming_the_customer(self):
        self.plan({"kl": 49.7})
        sheet, rows = self.sheet({"customer": None}, {"customer": "  "}, {"customer": ("ACME", "unreadable")},
                                 {"customer": ("ACME", "doubt")}, {"customer": ("ACME", "disputed")},
                                 {"customer": ("ACME", "rule")})
        self.check(sheet)
        got = [(self.current(r)["status"], self.current(r)["reason"]) for r in rows]
        self.assertEqual(got[:5], [("incomplete", "customer")] * 5)
        self.assertEqual(got[5][0], "ok")  # a rule flag is not one of the blocking flags

    def test_a10_each_missing_or_doubtful_field_is_named_and_a_bad_number_is_not_guessed(self):
        self.plan({"kl": 49.7})
        cases = [("thickness_mic", None), ("width_mm", "?"), ("length_mm", "0"), ("net_kg", "12 kg"),
                 ("net_kg", ("49.7", "doubt")), ("thickness_mic", "4 5"), ("net_kg", "-3")]
        sheet, rows = self.sheet(*({field: value} for field, value in cases))
        self.check(sheet)
        for (field, _), row in zip(cases, rows):
            with self.subTest(field=field):
                self.assertEqual((self.current(row)["status"], self.current(row)["reason"]), ("incomplete", field))
                self.assertEqual((self.current(row)["target_kg"], self.current(row)["shadow_status"]), (None, "incomplete"))

    def test_a10_no_photo_time_when_the_row_has_no_photo_or_its_cells_point_at_different_photos(self):
        self.plan({"kl": 49.7})
        every = ("customer", "film_type", "thickness_mic", "width_mm", "length_mm", "net_kg", "gross_kg")
        sheet, (nowhere, split, net_wins) = self.sheet({"photo_for": {f: None for f in every}},
                                                       {"net_kg": None}, {})
        other = self.conn.execute("INSERT INTO photos (sheet_id, path, sha256, uploaded_at) VALUES (?, 'o.jpg', 'o', ?)",
                                  (sheet, (SENT - timedelta(days=1)).isoformat())).lastrowid
        self.set_cell(split, "net_kg", "49.7")  # typed by the office: no photo on the net cell, so the others decide
        self.conn.execute("UPDATE cells SET source_photo_id = ? WHERE row_id = ? AND field = 'gross_kg'", (other, split))
        # a row whose net_kg cell names a photo uses it, whatever the other cells say
        self.conn.execute("UPDATE cells SET source_photo_id = ? WHERE row_id = ? AND field = 'gross_kg'", (other, net_wins))
        self.conn.commit()
        self.check(sheet)
        for row in (nowhere, split):
            self.assertEqual((self.current(row)["status"], self.current(row)["reason"]),
                             ("incomplete", "no_photo_time"))
        self.assertEqual(self.current(net_wins)["status"], "ok")
        self.assertEqual(self.current(net_wins)["photo_time"], SENT.isoformat())

    def test_a10_without_a_net_cell_the_other_ai_cells_give_the_photo_when_they_agree(self):
        self.plan({"kl": 49.7})
        sheet, (row,) = self.sheet({"net_kg": None})
        self.set_cell(row, "net_kg", "49.7")  # the office typed the net weight: no photo on that cell
        self.check(sheet)
        self.assertEqual((self.current(row)["status"], self.current(row)["photo_time"]), ("ok", SENT.isoformat()))

    def test_a10_photo_time_is_the_zalo_send_time_else_the_upload_time_never_the_sheets_latest_photo(self):
        self.plan({"kl": 49.7}, plan_time=SENT + timedelta(minutes=5))  # between the send time and the upload time
        sheet, (row,) = self.sheet({}, photo="zalo")
        web, (web_row,) = self.sheet({}, photo="web", shift=2)
        self.check(sheet)
        self.check(web)
        # v2.1.3 R2.1: the plan after the send time is used (and marked later); the web photo's upload time is after it
        self.assertEqual((self.current(row)["status"], self.current(row)["photo_time"], plan_came_later(self.current(row))),
                         ("ok", SENT.isoformat(), True))
        self.assertFalse(plan_came_later(self.current(web_row)))
        uploaded = SENT + timedelta(minutes=10)
        self.assertEqual((self.current(web_row)["status"], self.current(web_row)["photo_time"]),
                         ("ok", uploaded.isoformat()))
        self.conn.execute("INSERT INTO photos (sheet_id, path, sha256, uploaded_at) VALUES (?, 'late.jpg', 'late', ?)",
                          (sheet, (NOW + timedelta(days=1)).isoformat()))  # a later photo of the same sheet
        self.conn.commit()
        self.check(sheet)
        self.assertEqual(len(self.checks(row)), 1)  # the row's own photo still decides

    def test_a10_a_zalo_photo_with_no_send_time_uses_its_receipt_time(self):
        self.plan({"kl": 49.7}, plan_time=SENT - timedelta(minutes=30))
        sheet, (row,) = self.sheet({})
        self.conn.execute("UPDATE zalo_inbox SET sent_at = NULL, received_at = ?", ((SENT - timedelta(hours=2)).isoformat(),))
        self.conn.commit()
        self.check(sheet)
        # v2.1.3 R2.1: the plan at SENT - 30 min is after the receipt time, so it is used as a later plan
        self.assertEqual((self.current(row)["status"], self.current(row)["photo_time"], plan_came_later(self.current(row))),
                         ("ok", (SENT - timedelta(hours=2)).isoformat(), True))

    def test_a10_the_check_names_the_first_problem_inputs_before_the_photo(self):
        sheet, (row,) = self.sheet({"customer": None, "photo_for": {"net_kg": None}})
        self.conn.execute("UPDATE cells SET source_photo_id = NULL WHERE row_id = ?", (row,))
        self.conn.commit()
        self.check(sheet)
        self.assertEqual(self.current(row)["reason"], "customer")


class PureRecord(unittest.TestCase):
    """The pure module reads only its record."""

    def record(self, **over):
        cells = {f: {"value": v, "flag": "none"} for f, v in (("customer", "A"), ("thickness_mic", "45"),
                                                              ("width_mm", "1200"), ("length_mm", "1000"),
                                                              ("net_kg", "49.7"))}
        plan = {"file_id": 1, "lines": [{"id": 5, "version": 1, "sheet": "s", "row": 12, "kl": 49.7, "metres": 1005,
                                         "code": "CT1"}]}
        return weight_check.build_record(**{"cells": cells, "film_type": "x", "machine": "T1", "prev_length": None,
                                            "photo": {"id": 1, "time": NOW.isoformat(), "problem": None},
                                            "customer_canon": "A", "plan": plan, "formula": None, **over})

    def test_the_same_record_gives_the_same_fingerprint_and_result(self):
        one, two = self.record(), self.record()
        self.assertEqual(weight_check.fingerprint(one), weight_check.fingerprint(two))
        self.assertEqual(weight_check.compute(one), weight_check.compute(two))
        self.assertEqual(weight_check.compute(one).status, "ok")

    def test_every_input_of_the_decision_is_in_the_fingerprint(self):
        base = weight_check.fingerprint(self.record())
        other = lambda **kw: weight_check.fingerprint(self.record(**kw))
        self.assertNotEqual(base, other(machine="T2"))
        self.assertNotEqual(base, other(film_type="y"))
        self.assertNotEqual(base, other(photo={"id": 1, "time": (NOW + timedelta(1)).isoformat(), "problem": None}))
        self.assertNotEqual(base, other(tolerance={"pct": "6", "floor_kg": "1", "source": "default"}))
        self.assertNotEqual(base, other(formula={"id": 1, "version": 2, "shape": "flat", "density": "0.92",
                                                 "minus_one": 0, "multiplier": "1.0", "tolerance_pct": None}))

    def test_a_ditto_row_keeps_the_previous_dai_in_the_record_only_when_it_matters(self):
        cells = self.record()["cells"]
        plain = weight_check.build_record(cells={f: {"value": v[0], "flag": v[1]} for f, v in cells.items()},
                                          film_type="", machine="", prev_length="900", photo={"id": 1, "time": "t",
                                                                                              "problem": None},
                                          customer_canon="A", plan=None, formula=None)
        self.assertIsNone(plain["prev_length"])
        eleven = {f: {"value": v[0], "flag": v[1]} for f, v in cells.items()}
        eleven["length_mm"]["value"] = "11"
        self.assertEqual(weight_check.build_record(cells=eleven, film_type="", machine="", prev_length="900",
                                                   photo={"id": 1, "time": "t", "problem": None},
                                                   customer_canon="A", plan=None, formula=None)["prev_length"], "900")


if __name__ == "__main__":
    unittest.main()

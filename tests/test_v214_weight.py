"""v2.1.4: the weight target is the plan's kg per metre x the roll's own Dài (R1), the popover shows that working (R2) and
the first start of v2.1.4 rechecks every ok / over limit / unclear-plan row once (R3). Made-up data only: the numbers are
those of the PC sheets the spec names, with a made-up customer."""
import io
import json
import unittest
from contextlib import redirect_stdout
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from hasc import weight_check, weight_runner
from hasc.excel import build_daily_report
from hasc.excel.book import build_book
from hasc.excel.daily_report import OVER_LIMIT_NOTE
from hasc.web.office import get_office_sheets
from hasc.worker.__main__ import Loop
from hasc.worker.config import WorkerSettings
from tests.test_weight_page import PageDb
from tests.test_worker import FakeReader
from tests.weight_kit import NOW, SENT, WeightDb

DAY = timedelta(days=1)
HD = {"thickness": 52, "width": 520}  # HD GT 52x520
QM = {"thickness": 60, "width": 555}  # QM 60x555
HD_ROW = {"film_type": "HD GT", "thickness_mic": "52", "width_mm": "520"}
QM_ROW = {"film_type": "QM", "thickness_mic": "60", "width_mm": "555"}


def hd_plan(test, **kw):
    return test.plan({"kl": 98.08, "metres": 4020, "code": "HD-GT", **HD}, name="KHSX 12.26.xlsx", **kw)


class Target(WeightDb):
    """Acceptance 1 to 4: kg per metre x the row's Dài."""

    def result(self, net, length="3190", lines=({"kl": 98.08, "metres": 4020, **HD},), **row):
        self.plan(*lines)
        sheet, (roll,) = self.sheet({**HD_ROW, "net_kg": net, "length_mm": length, **row})
        self.check(sheet)
        return roll, self.current(roll)

    def test_a1_the_target_is_kg_per_metre_times_the_rolls_own_dai_not_the_printed_kl(self):
        _, check = self.result("78.6")
        self.assertEqual((check["status"], check["reason"]), ("ok", None))
        self.assertAlmostEqual(check["target_kg"], 77.8, places=1)
        self.assertAlmostEqual(check["target_kg"], 98.08 / 4020 * 3190, places=9)
        self.assertEqual(check["length"], 3190)

    def test_a1_a_light_roll_is_over_limit_by_minus_7_8(self):
        _, check = self.result("70.0")
        self.assertEqual(check["status"], "over_limit")
        self.assertAlmostEqual(check["diff_kg"], -7.8, places=1)

    def test_a1_the_used_kg_per_m_is_stored_in_the_inputs_and_the_check_is_version_2(self):
        _, check = self.result("78.6")
        record = json.loads(check["inputs"])
        self.assertAlmostEqual(float(record["kg_per_m"]), 98.08 / 4020, places=12)
        self.assertEqual((record["v"], check["check_version"]), (2, 2))
        self.assertEqual(weight_check.fingerprint(record), check["fingerprint"])

    def test_a1_the_printed_roll_length_gives_the_printed_kl(self):
        _, check = self.result("98.0", length="4020")
        self.assertEqual(check["status"], "ok")
        self.assertAlmostEqual(check["target_kg"], 98.08, places=9)

    def test_a1_a_change_of_kg_per_m_or_dai_is_a_new_check_row_and_an_unchanged_input_is_not(self):
        file_id, (line,) = self.plan({"kl": 98.08, "metres": 4020, **HD})
        sheet, (roll,) = self.sheet({**HD_ROW, "net_kg": "78.6", "length_mm": "3190"})
        self.assertEqual(self.check(sheet).written, 1)
        self.assertEqual(self.check(sheet).written, 0)
        self.conn.execute("UPDATE plan_lines SET kl = 100.0, version = version + 1 WHERE id = ?", (line,))
        self.conn.commit()
        self.assertEqual(self.check(sheet).written, 1)  # a plan line edited in place: the rate differs
        self.assertNotEqual(*[json.loads(c["inputs"])["kg_per_m"] for c in self.checks(roll)])
        self.set_cell(roll, "length_mm", "3200")
        self.assertEqual(self.check(sheet).written, 1)
        self.assertEqual([c["length"] for c in self.checks(roll)], [3190, 3190, 3200])

    def test_a1_a_check_of_a_row_with_the_same_target_as_version_1_is_still_a_new_row(self):
        file_id, (line,) = self.plan({"kl": 49.7, "metres": 1000})  # the row's Dài is the planned metres
        sheet, (roll,) = self.sheet({"net_kg": "49.7"})
        self.check(sheet)
        old = self.current(roll)
        record = json.loads(old["inputs"])
        record.pop("kg_per_m"), record.update(v=1)
        self.conn.execute("UPDATE weight_checks SET check_version = 1, inputs = ?, fingerprint = ? WHERE id = ?",
                          (json.dumps(record, sort_keys=True), weight_check.fingerprint(record), old["id"]))
        self.conn.commit()
        self.assertEqual(self.check(sheet).written, 1)
        self.assertEqual([c["target_kg"] for c in self.checks(roll)], [49.7, 49.7])
        self.assertEqual([c["check_version"] for c in self.checks(roll)], [1, 2])
        self.assertIn("kg_per_m", json.loads(self.current(roll)["inputs"]))

    def test_a2_two_lines_with_the_same_kg_per_m_agree_though_their_kl_differ(self):
        _, check = self.result("89.0", length="2970", lines=(
            {"kl": 83.45, "metres": 2770, **QM}, {"kl": 89.47, "metres": 2970, **QM}), **QM_ROW)
        self.assertEqual((check["status"], check["reason"]), ("ok", None))
        self.assertAlmostEqual(check["target_kg"], 89.47 * 0.99999, delta=0.05)
        self.assertEqual(len(json.loads(check["plan_line_ids"])), 2)
        self.assertTrue(check["source"].startswith("plan:"))

    def test_a2_two_lines_whose_kg_per_m_are_0_0300_and_0_0320_are_a_plan_conflict(self):
        roll, check = self.result("89.0", length="2970", lines=(
            {"kl": 30.0, "metres": 1000, **QM}, {"kl": 32.0, "metres": 1000, **QM}), **QM_ROW)
        self.assertEqual((check["status"], check["reason"], check["target_kg"], check["source"]),
                         ("no_rule", "plan_conflict", None, None))
        self.assertEqual(len(json.loads(check["plan_line_ids"])), 2)

    def test_a2_equal_kl_but_different_metres_is_a_conflict_because_the_rates_differ(self):
        _, check = self.result("89.0", length="2970", lines=(
            {"kl": 89.0, "metres": 2970, **QM}, {"kl": 89.0, "metres": 2770, **QM}), **QM_ROW)
        self.assertEqual((check["status"], check["reason"]), ("no_rule", "plan_conflict"))

    def test_a2_the_one_percent_boundary_is_exact(self):
        agree = {"kl": 30.3, "metres": 1000, **QM}, {"kl": 30.0, "metres": 1000, **QM}
        _, check = self.result("90.0", length="3000", lines=agree, **QM_ROW)
        self.assertEqual(check["status"], "ok")  # 30.3 / 30.0 is exactly 1.01
        sheet, (roll,) = self.sheet({**QM_ROW, "net_kg": "90.0", "length_mm": "3000"}, shift=2)
        self.conn.execute("UPDATE plan_lines SET kl = 30.31 WHERE kl = 30.3")
        self.conn.commit()
        self.check(sheet)
        self.assertEqual(self.current(roll)["reason"], "plan_conflict")

    def test_a3_a_line_with_no_metres_and_no_other_line_is_plan_no_metres_naming_the_line(self):
        for page_no, metres in enumerate((None, 0), start=2):
            with self.subTest(metres=metres):
                self.conn.execute("DELETE FROM plan_lines")
                self.conn.execute("DELETE FROM plan_files")
                file_id, (line,) = self.plan({"kl": 98.08, "metres": metres, "code": "HD-GT", **HD})
                sheet, (roll,) = self.sheet({**HD_ROW, "net_kg": "78.6", "length_mm": "3190"}, page_no=page_no)
                self.check(sheet)
                check = self.current(roll)
                self.assertEqual((check["status"], check["reason"], check["target_kg"], check["source"]),
                                 ("no_rule", "plan_no_metres", None, None))
                self.assertEqual((check["plan_file_id"], json.loads(check["plan_line_ids"]), check["plan_product_codes"]),
                                 (file_id, [line], "HD-GT"))
                self.assertIsNone(json.loads(check["inputs"])["kg_per_m"])

    def test_a3_a_line_without_metres_next_to_one_with_metres_is_left_out(self):
        file_id, (bare, metred) = self.plan({"kl": 80.0, "metres": None, **HD}, {"kl": 98.08, "metres": 4020, **HD})
        sheet, (roll,) = self.sheet({**HD_ROW, "net_kg": "78.6", "length_mm": "3190"})
        self.check(sheet)
        check = self.current(roll)
        self.assertEqual((check["status"], check["source"]), ("ok", f"plan:{metred}"))
        self.assertEqual(json.loads(check["plan_line_ids"]), [metred])
        self.assertAlmostEqual(check["target_kg"], 98.08 / 4020 * 3190, places=9)

    def test_a3_a_line_without_kl_is_no_plan_as_before(self):
        _, check = self.result("78.6", lines=({"kl": None, "metres": 4020, **HD},))
        self.assertEqual((check["status"], check["reason"]), ("no_rule", "no_plan"))

    def test_a4_a_ditto_dai_is_incomplete_as_before_and_a_missing_or_unreadable_dai_too(self):
        self.plan({"kl": 98.08, "metres": 4020, **HD})
        row = {**HD_ROW, "net_kg": "78.6"}
        sheet, (first, ditto) = self.sheet({**row, "length_mm": "3190"}, {**row, "length_mm": "11"})
        self.check(sheet)
        self.assertEqual([(self.current(r)["status"], self.current(r)["reason"]) for r in (first, ditto)],
                         [("ok", None), ("incomplete", "length_ditto")])
        self.assertIsNone(self.current(ditto)["target_kg"])
        for page_no, length in enumerate((None, ("3190", "unreadable"), ("3190", "doubt"), ("3190", "disputed")), start=2):
            alone, (roll,) = self.sheet({**row, "length_mm": length}, page_no=page_no)
            self.check(alone)
            self.assertEqual((self.current(roll)["status"], self.current(roll)["reason"]), ("incomplete", "length_mm"), length)

    def test_the_pure_computation_reads_only_its_record_and_agrees_with_the_stored_one(self):
        self.plan({"kl": 98.08, "metres": 4020, **HD})
        sheet, (roll,) = self.sheet({**HD_ROW, "net_kg": "78.6", "length_mm": "3190"})
        self.check(sheet)
        record = json.loads(self.current(roll)["inputs"])
        once, twice = weight_check.compute(record), weight_check.compute(json.loads(json.dumps(record)))
        self.assertEqual(once, twice)
        # the stored rate is the exact rate to 28 digits; the target is exact, so the two agree to the stored digits
        self.assertAlmostEqual(once.target, Decimal(record["kg_per_m"]) * 3190, delta=Decimal("1e-20"))

    def test_maychia_rows_stay_machine_not_checked(self):
        self.plan({"kl": 98.08, "metres": 4020, **HD})
        sheet, (roll,) = self.sheet({**HD_ROW, "net_kg": "78.6", "length_mm": "3190", "machine": "Máy Chia"})
        self.check(sheet)
        self.assertEqual((self.current(roll)["status"], self.current(roll)["reason"]),
                         ("no_rule", "machine_not_checked"))


class PcFixture(PageDb):
    """Acceptance 5 and 6 (and R2.2): the PC sheets 14 and 15, made-up customer."""

    def build(self):
        self.hd_file, (hd,) = hd_plan(self)
        _, (qm_small, qm_big) = self.plan({"kl": 83.45, "metres": 2770, "code": "CT1-03BH", **QM},
                                          {"kl": 89.47, "metres": 2970, "code": "CT1-03BH", **QM},
                                          name="KHSX 12.26.xlsx", plan_time=SENT - DAY * 4)
        self.sheet15, rolls15 = self.sheet(
            {**HD_ROW, "length_mm": "3190", "net_kg": "77.2"}, {**HD_ROW, "length_mm": "3190", "net_kg": "78.6"},
            {**QM_ROW, "length_mm": "2970", "net_kg": "88.6"}, {**QM_ROW, "length_mm": "2970", "net_kg": "89.8"},
            page_no=15)
        self.sheet14, rolls14 = self.sheet(
            {**HD_ROW, "length_mm": "3310", "net_kg": "80.8"}, {**HD_ROW, "length_mm": "3210", "net_kg": "78.6"},
            shift=2, page_no=14)
        for sheet in (self.sheet14, self.sheet15):
            self.check(sheet)
        return rolls15, rolls14

    def test_a5_every_row_of_sheets_14_and_15_is_ok(self):
        rolls15, rolls14 = self.build()
        for roll in (*rolls15, *rolls14):
            check = self.current(roll)
            self.assertEqual((check["status"], check["reason"]), ("ok", None), (check["length"], check["net_kg"]))
        self.assertAlmostEqual(self.current(rolls14[0])["target_kg"], 98.08 / 4020 * 3310, places=9)
        self.assertAlmostEqual(self.current(rolls14[1])["target_kg"], 98.08 / 4020 * 3210, places=9)
        self.assertEqual(len(json.loads(self.current(rolls15[2])["plan_line_ids"])), 2)  # the two QM lines agree

    def test_a5b_sheet_10_rows_2_and_3_of_08_12_ca_2_target_100_5_kg_and_both_ok(self):
        """PC sheet 10: two rolls of 2510 m (2 x 1270 m) of HD GT 65x680, 102.8 and 102.4 kg, KHSX 12.26 row 25 (1270 m,
        KL/cuộn 50.848768, total 203.32 kg). v2.1.3 compared with the printed 50.85 (+51.95 kg, `over_limit`)."""
        file_id, _ = self.plan(name="KHSX 12.26.xlsx", plan_time=SENT - DAY * 4)
        self.line(file_id, 25, customer="HD", thickness=65, width=680, kl=50.848768, metres=1270, code="HD-GT")
        self.conn.commit()
        sheet, (row2, row3) = self.sheet(
            *({"customer": "HD", "film_type": "HD GT", "thickness_mic": "65", "width_mm": "680", "length_mm": "2510",
               "net_kg": net} for net in ("102.8", "102.4")), shift=2, page_no=10)
        self.check(sheet)
        for roll, net in ((row2, 102.8), (row3, 102.4)):
            check = self.current(roll)
            self.assertEqual((check["status"], check["reason"]), ("ok", None), net)
            self.assertAlmostEqual(check["target_kg"], 100.5, delta=0.1)
            self.assertAlmostEqual(check["target_kg"], 50.848768 / 1270 * 2510, places=9)
            self.assertAlmostEqual(check["target_kg"], 100.4963, places=3)
            self.assertLess(abs(check["diff_kg"]), 2.4)
        self.assertGreater(102.8 - 50.848768, 51.9)  # against the printed KL/cuộn it was +51.95 kg, over_limit

    def test_a6_the_popover_of_the_hd_row_reads_the_working_exactly(self):
        rolls15, _ = self.build()
        table, _ = self.detail(self.sheet15)
        self.assertEqual(table.labels(), ["OK"] * 4)
        self.assertEqual(table.pop_lines()[1], ["Kế hoạch 0,0244 kg/m × 3190 m = 77,8 kg", "Thực tế 78,6 kg",
                                                "KHSX 12.26 · dòng 12"])
        self.assertEqual(table.pop_lines()[0][:2], ["Kế hoạch 0,0244 kg/m × 3190 m = 77,8 kg", "Thực tế 77,2 kg"])
        self.assertEqual(table.pop_lines()[2][:2], ["Kế hoạch 0,0301 kg/m × 2970 m = 89,5 kg", "Thực tế 88,6 kg"])

    def test_a6_a_light_roll_says_thieu_and_a_heavy_one_du_with_one_decimal(self):
        self.hd_file, _ = hd_plan(self)
        sheet, _ = self.sheet({**HD_ROW, "length_mm": "3190", "net_kg": "70.0"},
                              {**HD_ROW, "length_mm": "3190", "net_kg": "85.0"})
        self.check(sheet)
        table, _ = self.detail(sheet)
        self.assertEqual(table.labels(), ["Lệch cân", "Lệch cân"])
        self.assertEqual(table.pop_lines()[0], ["Kế hoạch 0,0244 kg/m × 3190 m = 77,8 kg", "Thực tế 70,0 kg",
                                                "Thiếu 7,8 kg", "KHSX 12.26 · dòng 12"])
        self.assertEqual(table.pop_lines()[1], ["Kế hoạch 0,0244 kg/m × 3190 m = 77,8 kg", "Thực tế 85,0 kg",
                                                "Dư 7,2 kg", "KHSX 12.26 · dòng 12"])

    def test_a6_a_fractional_dai_keeps_its_comma_and_a_later_plan_says_so(self):
        hd_plan(self, plan_time=SENT + DAY)
        sheet, _ = self.sheet({**HD_ROW, "length_mm": "3190,5", "net_kg": "78.6"})
        self.check(sheet)
        table, _ = self.detail(sheet)
        self.assertEqual(table.pop_lines()[0], ["Kế hoạch 0,0244 kg/m × 3190,5 m = 77,8 kg", "Thực tế 78,6 kg",
                                                "KH nhận sau ngày làm", "KHSX 12.26 · dòng 12"])

    def test_a6_a_row_without_metres_is_neutral_kh_thieu_so_met_and_names_the_khsx_line(self):
        self.plan({"kl": 98.08, "metres": None, "code": "HD-GT", **HD}, name="KHSX 12.26.xlsx")
        sheet, _ = self.sheet({**HD_ROW, "length_mm": "3190", "net_kg": "78.6"})
        self.check(sheet)
        table, text = self.detail(sheet)
        self.assertEqual(table.labels(), ["KH thiếu số mét"])
        self.assertEqual((table.rows[0]["tone"], table.rows[0]["icon"]), ("neutral", "dashed"))
        self.assertEqual(table.pop_lines()[0], ["KHSX 12.26 · dòng 12"])
        self.assertNotIn("Lệch cân", table.labels())

    def test_a6_a_check_written_before_v2_1_4_has_no_rate_and_shows_the_target_alone(self):
        self.build()
        for column, value in (("inputs", json.dumps({"v": 1, "plan": {}})), ("length", None)):
            self.conn.execute(f"UPDATE weight_checks SET {column} = ?", (value,))
        self.conn.commit()
        table, _ = self.detail(self.sheet15)
        self.assertEqual(table.pop_lines()[1][:2], ["Kế hoạch 77,8 kg", "Thực tế 78,6 kg"])
        self.conn.execute("UPDATE weight_checks SET inputs = 'not json'")
        self.conn.commit()
        self.assertEqual(self.detail(self.sheet15)[0].pop_lines()[1][:2], ["Kế hoạch 77,8 kg", "Thực tế 78,6 kg"])


class Screens(WeightDb):
    """R2.2: the clean daily report, the book notes and the Hồ sơ Cân column read the new statuses."""

    def make(self, net, lines, shift, **row):
        self.plan(*lines)
        sheet, (roll,) = self.sheet({**HD_ROW, "length_mm": "3190", "net_kg": net, **row}, shift=shift)
        self.conn.execute("UPDATE sheets SET status = 'reviewed' WHERE id = ?", (sheet,))
        self.conn.commit()
        self.check(sheet)
        return sheet, roll

    def notes(self):
        day = date(2026, 12, 13)
        sheets = [build_daily_report(self.conn, day, clean=True).active, *build_book(self.conn, day, day, clean=True).worksheets]
        return [str(c.value) for ws in sheets for r in ws.iter_rows() for c in r if c.value is not None]

    def labels(self):
        return {s["id"]: s["weight"]["label"] for s in get_office_sheets(self.conn, include_all_statuses=True)}

    def test_a5_ok_rolls_say_ok_and_add_no_lech_can_note(self):
        sheet, roll = self.make("78.6", ({"kl": 98.08, "metres": 4020, **HD},), shift=1)
        self.assertEqual(self.current(roll)["status"], "ok")
        self.assertEqual(self.labels()[sheet], "OK")
        self.assertFalse([c for c in self.notes() if "lệch cân" in c])

    def test_a5_over_limit_counts_in_the_note_and_the_cell_and_a_missing_metres_counts_as_neither(self):
        sheet, roll = self.make("70.0", ({"kl": 98.08, "metres": 4020, **HD},), shift=1)
        self.assertEqual(self.current(roll)["status"], "over_limit")
        self.assertEqual(self.labels()[sheet], "1 lệch")
        self.assertEqual(len([c for c in self.notes() if OVER_LIMIT_NOTE.format(1) in c]), 2)  # daily and book
        self.conn.execute("UPDATE plan_lines SET metres = NULL")
        self.conn.commit()
        self.check(sheet, now=NOW + DAY)
        self.assertEqual((self.current(roll)["status"], self.current(roll)["reason"]), ("no_rule", "plan_no_metres"))
        self.assertEqual(self.labels()[sheet], "—")
        self.assertFalse([c for c in self.notes() if "lệch cân" in c])

    def test_a5_a_sheet_of_ok_and_plan_no_metres_rows_is_ok_not_lech(self):
        self.plan({"kl": 98.08, "metres": 4020, **HD}, {"kl": 50.0, "metres": None, **QM})
        sheet, (hd, qm) = self.sheet({**HD_ROW, "length_mm": "3190", "net_kg": "78.6"},
                                     {**QM_ROW, "length_mm": "2970", "net_kg": "89.0"})
        self.conn.execute("UPDATE sheets SET status = 'reviewed' WHERE id = ?", (sheet,))
        self.conn.commit()
        self.check(sheet)
        self.assertEqual((self.current(hd)["status"], self.current(qm)["reason"]), ("ok", "plan_no_metres"))
        self.assertEqual(self.labels()[sheet], "OK")
        self.assertFalse([c for c in self.notes() if "lệch cân" in c])


class Rollout(WeightDb):
    """Acceptance 7 (R3.1, R3.2): the first start of v2.1.4 queues every ok / over limit / plan_conflict / no_plan row once."""
    OLD = SENT - 97 * DAY

    def v213(self, roll, status, reason=None, target=49.7, **kw):
        """Rewrite a row's newest check to what v2.1.3 stored for the same inputs: version 1, the printed KL/cuộn."""
        old = self.current(roll)
        record = json.loads(old["inputs"])
        record.pop("kg_per_m"), record.update(v=1)
        diff = None if status == "no_rule" else float(old["net_kg"]) - target
        self.conn.execute("""UPDATE weight_checks SET check_version = 1, inputs = ?, fingerprint = ?, status = ?, reason = ?,
                             target_kg = ?, diff_kg = ?, diff_pct = NULL WHERE id = ?""",
                          (json.dumps(record, sort_keys=True), weight_check.fingerprint(record), status, reason,
                           None if status == "no_rule" else target, diff, old["id"]))
        self.conn.commit()

    def setup_rows(self):
        """Seven sheets, one row each: the four that qualify (an old over_limit, an old ok, a plan_conflict, a no_plan,
        the first two 97 days old) and the three that must not be queued."""
        self.plan({"kl": 98.08, "metres": 4020, **HD}, {"kl": 90.0, "metres": 4020, **QM}, name="KHSX 12.26.xlsx")
        made = {}
        for name, row, sent, status, reason, target in [
                ("over", {**HD_ROW, "length_mm": "3190", "net_kg": "78.6"}, self.OLD, "over_limit", None, 98.08),
                ("ok", {**HD_ROW, "length_mm": "3190", "net_kg": "78.6"}, SENT, "ok", None, 78.6),
                ("conflict", {**HD_ROW, "length_mm": "3190", "net_kg": "78.6"}, SENT, "no_rule", "plan_conflict", None),
                ("incomplete", {**HD_ROW, "length_mm": None}, SENT, None, None, None),
                ("maychia", {**HD_ROW, "length_mm": "3190", "machine": "Máy Chia"}, SENT, None, None, None),
                ("noplan", {**HD_ROW, "length_mm": "3190", "customer": "NOBODY"}, SENT, None, None, None),
                ("nometres", {**QM_ROW, "length_mm": "3190"}, SENT, None, None, None)]:
            sheet, (roll,) = self.sheet(row, sent=sent, page_no=len(made) + 1, shift=1 + len(made) % 3)
            self.check(sheet, now=sent + DAY)
            if status:
                self.v213(roll, status, reason, target)
            made[name] = (sheet, roll)
        self.conn.execute("UPDATE plan_lines SET metres = NULL WHERE thickness = 60")  # QM has no metres: plan_no_metres
        self.conn.commit()
        self.check(made["nometres"][0], now=NOW)
        return made

    def test_a7_every_old_ok_over_limit_plan_conflict_and_no_plan_row_is_queued_once_whatever_its_age(self):
        made = self.setup_rows()
        self.assertEqual(self.current(made["over"][1])["status"], "over_limit")
        self.assertEqual(self.current(made["conflict"][1])["reason"], "plan_conflict")
        self.assertEqual(self.current(made["noplan"][1])["reason"], "no_plan")
        self.assertEqual(weight_runner.requeue_kg_per_m(self.conn, NOW), 4)
        self.assertEqual(self.queued(), sorted(made[name][0] for name in ("over", "ok", "conflict", "noplan")))
        self.assertEqual(self.conn.execute("SELECT value FROM app_settings WHERE key = ?",
                                           (weight_runner.RATE_REQUEUE_KEY,)).fetchone()[0], "4")

    def test_a7_incomplete_machine_not_checked_and_plan_no_metres_rows_are_not_queued(self):
        made = self.setup_rows()
        self.assertEqual(self.current(made["nometres"][1])["reason"], "plan_no_metres")
        self.assertEqual(self.current(made["maychia"][1])["reason"], "machine_not_checked")
        self.assertEqual(self.current(made["incomplete"][1])["status"], "incomplete")
        weight_runner.requeue_kg_per_m(self.conn, NOW)
        for name in ("incomplete", "maychia", "nometres"):
            self.assertNotIn(made[name][0], self.queued(), name)

    def test_a7_a_no_plan_row_older_than_45_days_written_db_finds_its_plan_once_the_alias_is_there(self):
        """R3.2: `DB` 46x460x2635 on 11/12, KHSX 12.26 row 42 is `Dũng Bình`; the alias came after the first check."""
        old = SENT - 46 * DAY
        file_id, _ = self.plan(name="KHSX 12.26.xlsx", plan_time=old - DAY)
        self.line(file_id, 42, customer="Dũng Bình", thickness=46, width=460, kl=84.5, metres=2635, code="DB-1")
        self.conn.commit()
        sheet, (roll,) = self.sheet({"customer": "DB", "film_type": "HD GT", "thickness_mic": "46", "width_mm": "460",
                                     "length_mm": "2635", "net_kg": "84.5"}, sent=old)
        self.check(sheet, now=old + DAY)
        self.assertEqual((self.current(roll)["status"], self.current(roll)["reason"]), ("no_rule", "no_plan"))
        self.assertEqual(weight_runner.requeue_kg_per_m(self.conn, NOW), 1)
        self.assertEqual(self.queued(), [sheet])
        self.assertEqual(weight_runner.drain(self.conn, NOW, aliases={"db": "Dũng Bình"}).written, 1)
        check = self.current(roll)
        self.assertEqual((check["status"], check["reason"]), ("ok", None))
        self.assertAlmostEqual(check["target_kg"], 84.5, places=9)
        self.assertEqual(len(self.checks(roll)), 2)  # the no_plan result stays as history
        self.assertIsNone(weight_runner.requeue_kg_per_m(self.conn, NOW + DAY))  # second start: nothing
        self.assertEqual(self.queued(), [])

    def test_a7_an_old_over_limit_superseded_by_machine_not_checked_or_incomplete_is_not_queued(self):
        """Two sheets whose old v2.1.3 `over_limit` was replaced by a newer check: one by `machine_not_checked` (the
        machine became Máy Chia), one by `incomplete` (the Dài was cleared). Neither is queued, and each newest check
        is the superseding one (not the old over_limit)."""
        self.plan({"kl": 98.08, "metres": 4020, **HD})
        chia, (chia_roll,) = self.sheet({**HD_ROW, "length_mm": "3190", "net_kg": "78.6", "machine": "T6"}, page_no=1)
        gap, (gap_roll,) = self.sheet({**HD_ROW, "length_mm": "3190", "net_kg": "78.6", "machine": "T6"}, page_no=2,
                                      shift=2)
        for sheet, roll in ((chia, chia_roll), (gap, gap_roll)):
            self.check(sheet)
            self.v213(roll, "over_limit", target=98.08)
        self.set_cell(chia_roll, "machine", "Máy Chia")
        self.set_cell(gap_roll, "length_mm", "")
        for sheet in (chia, gap):
            self.check(sheet, now=NOW + DAY)
        self.assertEqual(self.current(chia_roll)["reason"], "machine_not_checked")
        self.assertEqual((self.current(gap_roll)["status"], self.current(gap_roll)["reason"]),
                         ("incomplete", "length_mm"))
        self.assertEqual(len(self.checks(gap_roll)), 2)  # the old over_limit stays as history, no longer the newest
        self.assertEqual(weight_runner.requeue_kg_per_m(self.conn, NOW + DAY), 0)
        self.assertEqual(self.queued(), [])

    def test_a7_an_invalid_row_is_not_queued_and_a_withdrawn_form_layout_is_not_checkable(self):
        self.plan({"kl": 98.08, "metres": 4020, **HD})
        sheet, (roll,) = self.sheet({**HD_ROW, "length_mm": "3190", "net_kg": "78.6"})
        self.check(sheet)
        self.conn.execute("UPDATE rows SET invalid = 1 WHERE id = ?", (roll,))
        daily, (other,) = self.sheet({**HD_ROW, "length_mm": "3190", "net_kg": "78.6"}, shift=2)
        self.check(daily)
        self.conn.execute("UPDATE sheets SET layout = 'daily' WHERE id = ?", (daily,))
        self.conn.commit()
        self.assertEqual(weight_runner.requeue_kg_per_m(self.conn, NOW), 0)
        self.assertEqual(self.queued(), [])

    def test_a7_a_second_start_queues_nothing_and_logs_nothing(self):
        self.setup_rows()
        self.assertEqual(weight_runner.requeue_kg_per_m(self.conn, NOW), 4)
        self.drain()
        self.assertIsNone(weight_runner.requeue_kg_per_m(self.conn, NOW + DAY))
        self.assertIsNone(weight_runner.requeue_kg_per_m(self.connect(), NOW + DAY))
        self.assertEqual(self.queued(), [])

    def test_a7_draining_the_rechecks_turns_the_old_v2_1_3_results_into_the_new_ones_and_stores_kg_per_m(self):
        made = self.setup_rows()
        weight_runner.requeue_kg_per_m(self.conn, NOW)
        self.drain()
        for name, status in (("over", "ok"), ("ok", "ok")):
            check = self.current(made[name][1])
            self.assertEqual((check["status"], check["check_version"]), (status, 2), name)
            self.assertAlmostEqual(float(json.loads(check["inputs"])["kg_per_m"]), 98.08 / 4020, places=12)
            self.assertAlmostEqual(check["target_kg"], 98.08 / 4020 * 3190, places=9)
        self.assertEqual(len(self.checks(made["over"][1])), 2)  # the old result stays as history
        self.assertEqual(self.current(made["conflict"][1])["status"], "ok")  # one line now: no conflict
        self.assertEqual(self.current(made["noplan"][1])["reason"], "no_plan")  # rechecked, still no plan for NOBODY
        self.assertEqual(len(self.checks(made["noplan"][1])), 1)  # the same result is not written twice

    def test_a7_a_plan_conflict_of_two_lines_with_different_rates_stays_one_after_the_recheck(self):
        self.plan({"kl": 30.0, "metres": 1000, **HD}, {"kl": 32.0, "metres": 1000, **HD})
        sheet, (roll,) = self.sheet({**HD_ROW, "length_mm": "3190", "net_kg": "78.6"})
        self.check(sheet)
        self.assertEqual(weight_runner.requeue_kg_per_m(self.conn, NOW), 1)
        self.assertEqual(self.drain().written, 0)
        self.assertEqual(self.current(roll)["reason"], "plan_conflict")

    def test_a7_the_v2_1_3_and_v2_1_4_passes_both_queue_on_an_old_database(self):
        old, (old_roll,) = self.sheet({**HD_ROW, "length_mm": "3190", "net_kg": "78.6"}, sent=self.OLD)
        self.check(old, now=self.OLD + DAY)
        self.assertEqual(self.current(old_roll)["reason"], "no_plan")
        self.plan({"kl": 98.08, "metres": 4020, **HD}, plan_time=SENT - DAY)
        done, (done_roll,) = self.sheet({**HD_ROW, "length_mm": "3190", "net_kg": "78.6"}, shift=2)
        self.check(done)
        self.assertEqual(self.current(done_roll)["status"], "ok")
        self.assertEqual(weight_runner.requeue_no_plan(self.conn, NOW), 1)
        self.assertEqual(weight_runner.requeue_kg_per_m(self.conn, NOW), 2)  # the no_plan sheet again, and the ok one
        self.assertEqual(self.queued(), sorted([old, done]))
        self.drain()
        self.assertEqual(self.current(old_roll)["status"], "ok")  # the later plan, kg per metre x Dài

    def test_a7_the_worker_start_runs_both_steps_logs_the_count_and_a_second_start_queues_nothing(self):
        made = self.setup_rows()
        out = io.StringIO()
        with redirect_stdout(out):
            Loop(self.conn, FakeReader(), self.root, self.root, WorkerSettings(), lambda: NOW).step()
            Loop(self.conn, FakeReader(), self.root, self.root, WorkerSettings(), lambda: NOW + DAY).step()
        log = out.getvalue()
        self.assertEqual(log.count("Weight recheck (kg per metre): 4 sheets queued once"), 1)
        self.assertEqual(log.count("(no plan)"), 1)
        self.assertEqual(self.queued(), [])
        self.assertEqual(self.current(made["over"][1])["status"], "ok")

    def test_a7_a_failing_step_does_not_skip_the_other_and_is_retried_on_the_next_pass(self):
        self.setup_rows()
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.object(weight_runner, "requeue_no_plan", side_effect=[OSError("disk"), 1]):
            loop = Loop(self.conn, FakeReader(), self.root, self.root, WorkerSettings(), lambda: NOW)
            loop._weight_requeue(NOW)
            self.assertIn("Weight requeue (no plan) failed: OSError", out.getvalue())
            self.assertIn("(kg per metre): 4 sheets queued once", out.getvalue())
            self.assertEqual([label for label, _ in loop.requeue_steps], ["no plan"])
            self.assertEqual(loop.weight.failed, 1)
            loop._weight_requeue(NOW + DAY)
        self.assertIn("(no plan): 1 sheets queued once", out.getvalue())
        self.assertEqual(loop.requeue_steps, [])
        self.assertIsNone(weight_runner.requeue_kg_per_m(self.conn, NOW))

    def test_a7_a_failing_kg_per_m_step_does_not_skip_the_no_plan_step(self):
        self.setup_rows()
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.object(weight_runner, "requeue_kg_per_m", side_effect=OSError("disk")):
            loop = Loop(self.conn, FakeReader(), self.root, self.root, WorkerSettings(), lambda: NOW)
            loop._weight_requeue(NOW)
        self.assertIn("(no plan):", out.getvalue())
        self.assertEqual([label for label, _ in loop.requeue_steps], ["kg per metre"])


class PageNeedsPending(PageDb):
    def test_a7_a_sheet_waiting_for_the_startup_recheck_shows_dang_tinh(self):
        self.plan({"kl": 98.08, "metres": 4020, **HD}, name="KHSX 12.26.xlsx")
        sheet, _ = self.sheet({**HD_ROW, "length_mm": "3190", "net_kg": "78.6"})
        self.check(sheet)
        weight_runner.requeue_kg_per_m(self.conn, NOW)
        self.assertEqual(self.detail(sheet)[0].labels(), ["Đang tính…"])
        self.drain()
        self.assertEqual(self.detail(sheet)[0].labels(), ["OK"])


if __name__ == "__main__":
    unittest.main()


class PlanLockSurvivesNoRule(WeightDb):
    """TEST r1 F01: a roll locked to plan file 1 keeps it when v2.1.4 turns its result into `plan_no_metres` or
    `plan_conflict` (both store the file but no `plan:` source), whatever file 2 came since."""

    def locked(self, *lines):
        """File 1 (older plan time) holds the lines; the roll is `ok` against it. File 2 (a newer plan time, still before
        the photo, so a fresh selection would take it) comes after."""
        one, ids = self.plan(*lines, plan_time=SENT - 3 * DAY, name="KHSX 12.25.xlsx")
        sheet, (roll,) = self.sheet({**HD_ROW, "net_kg": "78.6", "length_mm": "3190"})
        self.check(sheet)
        self.assertEqual((self.current(roll)["plan_file_id"], self.current(roll)["status"]), (one, "ok"))
        two, _ = self.plan({"kl": 98.08, "metres": 4020, **HD}, plan_time=SENT - 1 * DAY, name="KHSX 12.26.xlsx")
        return one, two, ids, sheet, roll

    def test_f01_a_lock_on_file_1_survives_plan_no_metres(self):
        one, two, (line,), sheet, roll = self.locked({"kl": 98.08, "metres": 4020, **HD})
        self.conn.execute("UPDATE plan_lines SET metres = NULL, version = version + 1 WHERE id = ?", (line,))
        self.conn.commit()
        self.check(sheet, now=NOW + DAY)
        self.assertEqual((self.current(roll)["reason"], self.current(roll)["plan_file_id"]), ("plan_no_metres", one))
        self.assertIsNone(self.current(roll)["source"])
        self.check(sheet, now=NOW + 2 * DAY)  # the next check: the lock must still hold
        check = self.current(roll)
        self.assertEqual((check["status"], check["reason"], check["plan_file_id"]), ("no_rule", "plan_no_metres", one))
        self.assertNotIn(two, {c["plan_file_id"] for c in self.checks(roll)})

    def test_f01_a_lock_on_file_1_survives_plan_conflict(self):
        one, two, (first, second), sheet, roll = self.locked(
            {"kl": 98.08, "metres": 4020, **HD}, {"kl": 98.08, "metres": 4020, **HD})
        self.conn.execute("UPDATE plan_lines SET kl = 120.0, version = version + 1 WHERE id = ?", (second,))
        self.conn.commit()
        self.check(sheet, now=NOW + DAY)
        self.assertEqual((self.current(roll)["reason"], self.current(roll)["plan_file_id"]), ("plan_conflict", one))
        self.check(sheet, now=NOW + 2 * DAY)
        check = self.current(roll)
        self.assertEqual((check["status"], check["reason"], check["plan_file_id"]), ("no_rule", "plan_conflict", one))
        self.assertNotIn(two, {c["plan_file_id"] for c in self.checks(roll)})

    def test_f01_a_no_plan_or_incomplete_check_does_not_lock(self):
        one, _ = self.plan({"kl": 98.08, "metres": 4020, **HD}, plan_time=SENT - 3 * DAY)
        sheet, (roll,) = self.sheet({**HD_ROW, "net_kg": "78.6", "length_mm": "3190"})
        self.check(sheet)
        self.conn.execute("UPDATE plan_lines SET kl = NULL WHERE file_id = ?", (one,))
        self.conn.commit()
        self.check(sheet, now=NOW + DAY)
        self.assertEqual((self.current(roll)["reason"], self.current(roll)["plan_file_id"]), ("no_plan", one))
        two, _ = self.plan({"kl": 98.08, "metres": 4020, **HD}, plan_time=SENT - 1 * DAY)
        self.check(sheet, now=NOW + 2 * DAY)
        self.assertEqual((self.current(roll)["status"], self.current(roll)["plan_file_id"]), ("ok", two))


class ExactArithmetic(WeightDb):
    """TEST r1 F02: the 1% agreement and the 5% limit are exact, not rounded to 28 digits."""

    def test_f02_two_lines_with_an_exact_1_01_ratio_and_a_repeating_rate_agree(self):
        lines = ({"kl": 30, "metres": 1827, **HD}, {"kl": 30.3, "metres": 1827, **HD})
        file_id, _ = self.plan(*lines)
        sheet, (roll,) = self.sheet({**HD_ROW, "net_kg": "30", "length_mm": "1827"})
        self.check(sheet)
        check = self.current(roll)
        self.assertEqual((check["status"], check["reason"]), ("ok", None))

    def test_f02_a_net_exactly_at_the_5_percent_limit_of_a_repeating_rate_is_ok(self):
        self.plan({"kl": 30, "metres": 1066, **HD})
        sheet, (roll,) = self.sheet({**HD_ROW, "net_kg": "28.5", "length_mm": "1066"})
        self.check(sheet)
        check = self.current(roll)
        self.assertEqual((check["status"], check["reason"]), ("ok", None))
        self.assertEqual(Decimal(repr(check["target_kg"])), Decimal("30"))
        self.assertEqual(Decimal(repr(check["diff_kg"])), Decimal("-1.5"))

    def test_f02_compute_returns_decimal_fields_and_judge_takes_decimal_or_fraction(self):
        from fractions import Fraction
        record = weight_check.build_record(
            cells={f: {"value": v, "flag": "none"} for f, v in zip(
                weight_check.INPUT_FIELDS, ("ACME", "52", "520", "1066", "28.5"))},
            film_type="HD GT", machine="T1", prev_length=None,
            photo={"id": 1, "time": SENT.isoformat(), "problem": None}, customer_canon="ACME",
            plan={"file_id": 1, "lines": [{"id": 1, "version": 1, "sheet": "s", "row": 1, "kl": 30.0, "metres": 1066.0,
                                           "code": None}]}, formula=None)
        result = weight_check.compute(record)
        self.assertEqual(result.status, "ok")
        for field in (result.target, result.diff_kg, result.diff_pct):
            self.assertIsInstance(field, Decimal)
        self.assertEqual(weight_check.judge(Decimal(28), Decimal(30), Decimal(5), Decimal(1))[0], "over_limit")
        self.assertEqual(weight_check.judge(Fraction(57, 2), Fraction(30), Fraction(5), Fraction(1))[0], "ok")


class PopoverGuards(PageDb):
    """TEST r1 F03, F04, F05: the popover names every line without metres, survives a malformed stored record and shows
    the Dài as it was calculated."""

    def test_f03_two_lines_without_metres_name_both_rows(self):
        file_id, _ = self.plan(name="KHSX 12.26.xlsx")
        for row in (31, 47):
            self.line(file_id, row, thickness=52, width=520, kl=98.08, metres=None, code="HD-GT")
        self.conn.commit()
        sheet, _ = self.sheet({**HD_ROW, "length_mm": "3190", "net_kg": "78.6"})
        self.check(sheet)
        table, _ = self.detail(sheet)
        self.assertEqual(table.labels(), ["KH thiếu số mét"])
        self.assertEqual(table.pop_lines()[0], ["KHSX 12.26 · dòng 31, 47"])

    def no_metres_lines(self, *where):
        """A plan file with one HD GT line without metres per (worksheet, row) and a sheet checked against it."""
        file_id, _ = self.plan(name="KHSX 12.26.xlsx")
        for sheet_name, row in where:
            self.line(file_id, row, thickness=52, width=520, kl=98.08, metres=None, code="HD-GT", sheet=sheet_name)
        self.conn.commit()
        sheet, _ = self.sheet({**HD_ROW, "length_mm": "3190", "net_kg": "78.6"})
        self.check(sheet)
        return self.detail(sheet)[0]

    def test_r2_01_two_lines_without_metres_on_two_worksheets_name_both_worksheets(self):
        table = self.no_metres_lines(("KHSX 12.26", 12), ("khsx song sao", 12))
        self.assertEqual(table.labels(), ["KH thiếu số mét"])
        self.assertEqual(table.pop_lines()[0], ["KHSX 12.26 · KHSX 12.26 dòng 12, khsx song sao dòng 12"])

    def test_r2_01_two_lines_on_one_worksheet_name_it_when_the_row_exists_on_another_worksheet(self):
        file_id, _ = self.plan(name="KHSX 12.26.xlsx")
        self.line(file_id, 12, thickness=99, width=99, kl=1, metres=1, code="X", sheet="KHSX 12.26")
        for row in (12, 19):
            self.line(file_id, row, thickness=52, width=520, kl=98.08, metres=None, code="HD-GT", sheet="khsx song sao")
        self.conn.commit()
        sheet, _ = self.sheet({**HD_ROW, "length_mm": "3190", "net_kg": "78.6"})
        self.check(sheet)
        self.assertEqual(self.detail(sheet)[0].pop_lines()[0], ["KHSX 12.26 · khsx song sao · dòng 12, 19"])

    def test_r2_01_two_lines_on_one_worksheet_with_unique_rows_keep_the_plain_form(self):
        table = self.no_metres_lines(("khsx song sao", 31), ("khsx song sao", 47))
        self.assertEqual(table.pop_lines()[0], ["KHSX 12.26 · dòng 31, 47"])

    def test_f03_two_ok_lines_still_say_how_many(self):
        file_id, _ = self.plan(name="KHSX 12.26.xlsx")
        for row in (31, 47):
            self.line(file_id, row, thickness=52, width=520, kl=98.08, metres=4020, code="HD-GT")
        self.conn.commit()
        sheet, _ = self.sheet({**HD_ROW, "length_mm": "3190", "net_kg": "78.6"})
        self.check(sheet)
        self.assertIn("KHSX 12.26 · 2 dòng", self.detail(sheet)[0].pop_lines()[0])

    def rewrite_inputs(self, sheet, **changes):
        row = self.conn.execute("SELECT id, inputs FROM weight_checks WHERE sheet_id = ?", (sheet,)).fetchone()
        record = json.loads(row["inputs"])
        record.update(changes)
        self.conn.execute("UPDATE weight_checks SET inputs = ? WHERE id = ?", (json.dumps(record), row["id"]))
        self.conn.commit()

    def ok_sheet(self, length="3190"):
        """A new `ok` sheet against one HD GT plan line (the plan is made on the first call)."""
        if not self.conn.execute("SELECT 1 FROM plan_files").fetchone():
            hd_plan(self)
        number = self.conn.execute("SELECT COUNT(*) FROM sheets").fetchone()[0] + 1
        sheet, _ = self.sheet({**HD_ROW, "length_mm": length, "net_kg": "78.6"}, page_no=number)
        self.check(sheet)
        return sheet

    def test_f04_a_plan_that_is_not_an_object_never_breaks_the_page(self):
        for bad in (True, "x", [1], 5):
            with self.subTest(plan=bad):
                sheet = self.ok_sheet()
                self.rewrite_inputs(sheet, plan=bad)
                table, _ = self.detail(sheet)
                self.assertEqual(table.labels(), ["OK"])
                self.assertNotIn("KH nhận sau ngày làm", table.pop_lines()[0])

    def test_f04_a_kg_per_m_that_is_not_a_finite_positive_number_falls_back_to_the_target_alone(self):
        for bad in ("1e500", "nan", "inf", "-inf", True, "0", "-1", 1e999, [1], {}):
            with self.subTest(kg_per_m=bad):
                sheet = self.ok_sheet()
                self.rewrite_inputs(sheet, kg_per_m=bad)
                table, text = self.detail(sheet)
                self.assertEqual(table.pop_lines()[0][:2], ["Kế hoạch 77,8 kg", "Thực tế 78,6 kg"])
                self.assertNotRegex(text.lower(), r"\bnan kg/m|\binf kg/m")

    def test_f04_a_length_that_is_not_a_finite_positive_number_falls_back_to_the_target_alone(self):
        for bad in (0, -5, float("nan"), float("inf"), None):
            with self.subTest(length=bad):
                sheet = self.ok_sheet()
                self.conn.execute("UPDATE weight_checks SET length = ? WHERE sheet_id = ?", (bad, sheet))
                self.conn.commit()
                table, _ = self.detail(sheet)
                self.assertEqual(table.pop_lines()[0][:2], ["Kế hoạch 77,8 kg", "Thực tế 78,6 kg"])

    def test_f05_a_dai_of_3190_125_shows_all_three_decimals(self):
        sheet = self.ok_sheet(length="3190,125")
        table, _ = self.detail(sheet)
        self.assertIn("× 3190,125 m =", table.pop_lines()[0][0])

    def test_r2_02_a_dai_with_more_digits_than_a_float_shows_exactly_as_calculated(self):
        sheet = self.ok_sheet(length="3190,123456789012345678")
        table, _ = self.detail(sheet)
        self.assertIn("× 3190,123456789012345678 m =", table.pop_lines()[0][0])

    def test_r2_02_a_corrupted_length_column_still_falls_back_whatever_the_cells_say(self):
        for bad in (None, 0, -1, "nan", float("inf")):
            with self.subTest(length=bad):
                sheet = self.ok_sheet()
                self.conn.execute("UPDATE weight_checks SET length = ? WHERE sheet_id = ?", (bad, sheet))
                self.conn.commit()
                self.assertEqual(json.loads(self.conn.execute(
                    "SELECT inputs FROM weight_checks WHERE sheet_id = ?", (sheet,)).fetchone()["inputs"]
                )["cells"]["length_mm"][0], "3190")
                self.assertEqual(self.detail(sheet)[0].pop_lines()[0][:2], ["Kế hoạch 77,8 kg", "Thực tế 78,6 kg"])

    def test_r2_02_corrupted_cells_fall_back_to_the_length_column(self):
        for bad in (None, 123, {"length_mm": True}, {"length_mm": ["not-a-number"]}, {"length_mm": ["1e500"]},
                    {"length_mm": ["9999"]}, {"length_mm": []}, {"length_mm": [None]}):
            with self.subTest(cells=bad):
                sheet = self.ok_sheet()
                self.rewrite_inputs(sheet, cells=bad)
                table, _ = self.detail(sheet)
                self.assertEqual(table.pop_lines()[0][:2], ["Kế hoạch 0,0244 kg/m × 3190 m = 77,8 kg", "Thực tế 78,6 kg"])

    def test_f05_metres_format(self):
        from hasc.web.weight_view import metres
        self.assertEqual([metres(v) for v in (3190, 3190.0, 3190.5, 3190.125, 0.5, 1e7)],
                         ["3190", "3190", "3190,5", "3190,125", "0,5", "10000000"])

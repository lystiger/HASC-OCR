"""v2.1.3 R1 (row machines, Máy Chia) and R2 (a plan applies to rows that have none yet). Made-up data only."""
import unittest
from datetime import datetime, timedelta, timezone

from hasc import plan_targets, weight_runner
from hasc.excel.daily_report import _over_limit_rows
from hasc.web.weight_view import row_views
from tests.test_row_machines import PLANS, START, product
from tests.weight_kit import NOW, PLAN_TIME, SENT, WeightDb, plan_came_later

from hasc.plans import assign_row_machines

DAY = timedelta(days=1)


def written(rows):
    return [(r["cells"]["machine"]["value"], bool(r["cells"]["machine"].get("inherited")),
             bool(r["cells"]["machine"].get("doubt"))) for r in rows]


class RowMachines(unittest.TestCase):
    def test_a1_a_written_other_machine_replaces_the_carry_and_is_carried_with_doubt(self):
        rows = [product(machine="T6"), product(), product(machine="Máy Chia"), product(), product()]
        assign_row_machines(rows, PLANS, START)
        self.assertEqual(written(rows), [("T6", False, False), ("T6", True, False), ("Máy Chia", False, False),
                                         ("Máy Chia", True, True), ("Máy Chia", True, True)])

    def test_a1_recognised_machines_carry_as_before(self):
        rows = [product(machine="T6"), product(), product(machine="T1"), product()]
        assign_row_machines(rows, PLANS, START)
        self.assertEqual(written(rows), [("T6", False, False), ("T6", True, False), ("T1", False, False),
                                         ("T1", True, False)])

    def test_a1_a_recognised_machine_after_maychia_carries_clean(self):
        rows = [product(machine="  Máy Chia "), product(), product(machine="t 6"), product()]
        assign_row_machines(rows, PLANS, START)
        self.assertEqual(written(rows)[1:], [("  Máy Chia ".strip(), True, True), ("t 6", False, False),
                                             ("T6", True, False)])


class MachineNotChecked(WeightDb):
    def test_a2_a_maychia_row_is_not_checked_and_shows_a_dash_with_a_line(self):
        _, (line,) = self.plan({"kl": 49.7})
        sheet, (chia, normal) = self.sheet({"machine": "Máy Chia", "net_kg": "80"}, {"machine": "T6", "net_kg": "80"})
        self.check(sheet)
        check = self.current(chia)
        self.assertEqual((check["status"], check["reason"], check["target_kg"], check["plan_file_id"],
                          check["plan_line_ids"], check["shadow_target"]),
                         ("no_rule", "machine_not_checked", None, None, None, None))
        self.assertEqual(self.current(normal)["status"], "over_limit")
        view = row_views(self.conn, sheet)[chia]
        self.assertEqual((view["label"], view["tone"], view["lines"]), ("—", "neutral", ["Máy Chia: không kiểm cân"]))
        self.assertEqual(_over_limit_rows(self.conn, sheet), {normal})

    def test_a2_the_machine_is_folded_for_case_accents_spaces_and_d_stroke(self):
        self.plan({"kl": 49.7})
        sheet, rows = self.sheet(*({"machine": m} for m in ("MAY CHIA", "may  chia", "Máy-Chia".replace("-", " "))))
        self.check(sheet)
        self.assertEqual([self.current(r)["reason"] for r in rows], ["machine_not_checked"] * 3)

    def test_a2_a_website_sheet_with_maychia_in_its_row_cell_is_not_checked_either(self):
        self.plan({"kl": 49.7})
        sheet, (row,) = self.sheet({"machine": "Máy Chia"}, photo="web")
        self.check(sheet)
        self.assertEqual(self.current(row)["reason"], "machine_not_checked")

    def test_a2_a_maychia_row_with_missing_inputs_is_still_not_a_check_problem(self):
        sheet, (row,) = self.sheet({"machine": "Máy Chia", "net_kg": None})
        self.check(sheet)
        self.assertEqual(self.current(row)["reason"], "machine_not_checked")


def lines_for(conn, at):
    return plan_targets.candidate_lines(conn, "ACME", 45, 1200, at, {})


class LaterPlans(WeightDb):
    def test_a3_a_plan_after_the_photo_is_used_when_no_plan_came_before(self):
        file_id, (line,) = self.plan({"kl": 49.7}, plan_time=SENT + 11 * DAY)
        sheet, (row,) = self.sheet({"net_kg": "49.7"})
        self.check(sheet)
        check = self.current(row)
        self.assertEqual((check["status"], check["plan_file_id"]), ("ok", file_id))
        self.assertTrue(plan_came_later(check))
        self.assertIn("KH nhận sau ngày làm", row_views(self.conn, sheet)[row]["lines"])

    def test_a3_the_oldest_later_plan_wins(self):
        newer, _ = self.plan({"kl": 80}, plan_time=SENT + 20 * DAY)
        older, _ = self.plan({"kl": 49.7}, plan_time=SENT + 5 * DAY)
        self.assertEqual({r["file_id"] for r in lines_for(self.conn, SENT)}, {older})

    def test_a3_equal_later_plan_times_take_the_earlier_received_file(self):
        first, _ = self.plan({"kl": 49.7}, plan_time=SENT + DAY)
        self.plan({"kl": 80}, plan_time=SENT + DAY)
        self.assertEqual({r["file_id"] for r in lines_for(self.conn, SENT)}, {first})

    def test_a3_a_plan_before_the_photo_is_unchanged_and_not_marked_later(self):
        before, (line,) = self.plan({"kl": 49.7}, plan_time=SENT - 2 * DAY)
        self.plan({"kl": 80}, plan_time=SENT + 5 * DAY)
        sheet, (row,) = self.sheet({"net_kg": "49.7"})
        self.check(sheet)
        check = self.current(row)
        self.assertEqual((check["plan_file_id"], check["status"], plan_came_later(check)), (before, "ok", False))
        self.assertNotIn("KH nhận sau ngày làm", row_views(self.conn, sheet)[row]["lines"])

    def test_a3_photo_15_12_with_plans_14_12_and_20_12_uses_14_12(self):
        photo = datetime(2026, 12, 15, 3, 0, tzinfo=timezone.utc)
        a, _ = self.plan({"kl": 49.7}, plan_time=datetime(2026, 12, 14, 3, 0, tzinfo=timezone.utc))
        self.plan({"kl": 80}, plan_time=datetime(2026, 12, 20, 3, 0, tzinfo=timezone.utc))
        self.assertEqual({r["file_id"] for r in lines_for(self.conn, photo)}, {a})

    def test_a3_photo_03_12_with_only_plan_14_12_uses_it(self):
        photo = datetime(2026, 12, 3, 3, 0, tzinfo=timezone.utc)
        a, _ = self.plan({"kl": 49.7}, plan_time=datetime(2026, 12, 14, 3, 0, tzinfo=timezone.utc))
        self.assertEqual({r["file_id"] for r in lines_for(self.conn, photo)}, {a})

    def test_a3_the_r9_selector_never_looks_past_the_photo_time(self):
        self.plan({"kl": 49.7}, plan_time=SENT + DAY)
        self.assertTrue(lines_for(self.conn, SENT))
        self.assertEqual(plan_targets.candidate_lines(self.conn, "ACME", 45, 1200, SENT, {}, later=False), [])
        self.assertIsNone(plan_targets.current_plan_line(self.conn, "ACME", 45, 1200, SENT, {}))

    def test_a3_a_withdrawn_later_plan_is_not_used(self):
        self.plan({"kl": 49.7}, plan_time=SENT + DAY, status="withdrawn")
        self.assertEqual(lines_for(self.conn, SENT), [])

    def test_a3_a_row_keeps_its_plan_when_a_second_import_comes_after_its_photo(self):
        a, (line,) = self.plan({"kl": 49.7}, plan_time=SENT - 2 * DAY)
        sheet, (row,) = self.sheet({"net_kg": "49.7"})
        self.check(sheet)
        self.plan({"kl": 80}, plan_time=SENT + 3 * DAY)  # plan B, imported after the row's photo
        weight_runner.sweep(self.conn, NOW + timedelta(minutes=10), aliases={})
        self.check(sheet, now=NOW + timedelta(hours=1))
        self.assertEqual((self.current(row)["plan_file_id"], self.current(row)["status"]), (a, "ok"))
        self.assertEqual(len(self.checks(row)), 1)

    def test_a3_a_row_checked_against_a_later_plan_keeps_it_when_a_newer_plan_comes(self):
        b, _ = self.plan({"kl": 49.7}, plan_time=SENT + 3 * DAY)
        sheet, (row,) = self.sheet({"net_kg": "49.7"})
        self.check(sheet)
        self.plan({"kl": 80}, plan_time=SENT + 9 * DAY)
        self.check(sheet, now=NOW + timedelta(hours=1))
        self.assertEqual((self.current(row)["plan_file_id"], self.current(row)["status"]), (b, "ok"))
        self.assertEqual(len(self.checks(row)), 1)


class RequeueNoPlan(WeightDb):
    def test_a4_every_no_plan_sheet_is_queued_once_even_when_older_than_45_days(self):
        old = SENT - 60 * DAY
        sheet_old, (row_old,) = self.sheet({"net_kg": "49.7"}, sent=old)
        sheet_new, (row_new,) = self.sheet({"net_kg": "49.7"}, shift=2)
        sheet_ok, (row_ok,) = self.sheet({"customer": "OTHER"}, shift=1, page_no=2)
        self.check(sheet_old, now=old + DAY)
        self.check(sheet_new)
        self.plan({"customer": "OTHER", "kl": 49.7}, plan_time=SENT - DAY)
        self.check(sheet_ok)
        self.assertEqual(self.current(row_old)["reason"], "no_plan")
        self.assertEqual(self.queued(), [])
        self.assertEqual(weight_runner.requeue_no_plan(self.conn, NOW), 2)
        self.assertEqual(self.queued(), sorted([sheet_old, sheet_new]))
        self.drain()
        self.assertEqual(self.queued(), [])
        self.assertIsNone(weight_runner.requeue_no_plan(self.conn, NOW))
        self.assertEqual(self.queued(), [])

    def test_a4_the_requeued_old_sheet_finds_the_later_plan(self):
        old = SENT - 60 * DAY
        sheet, (row,) = self.sheet({"net_kg": "49.7"}, sent=old)
        self.check(sheet, now=old + DAY)
        file_id, _ = self.plan({"kl": 49.7}, plan_time=SENT)
        weight_runner.requeue_no_plan(self.conn, NOW)
        self.drain()
        self.assertEqual((self.current(row)["status"], self.current(row)["plan_file_id"]), ("ok", file_id))

    def test_a4_a_second_worker_start_does_not_queue_again(self):
        sheet, (row,) = self.sheet({"net_kg": "49.7"})
        self.check(sheet)
        self.assertEqual(weight_runner.requeue_no_plan(self.conn, NOW), 1)
        self.drain()
        self.assertEqual(self.current(row)["reason"], "no_plan")
        second = self.connect()
        self.assertIsNone(weight_runner.requeue_no_plan(second, NOW + DAY))
        self.assertEqual(self.queued(), [])

    def test_a4_the_worker_loop_requeues_on_its_first_pass_only_and_logs_the_count(self):
        from contextlib import redirect_stdout
        import io
        from hasc.worker.__main__ import Loop
        from hasc.worker.config import WorkerSettings
        from tests.test_worker import FakeReader

        old = SENT - 60 * DAY
        sheet, (row,) = self.sheet({"net_kg": "49.7"}, sent=old)
        self.check(sheet, now=old + DAY)
        self.plan({"kl": 49.7}, plan_time=SENT)
        out = io.StringIO()
        with redirect_stdout(out):
            Loop(self.conn, FakeReader(), self.root, self.root, WorkerSettings(), lambda: NOW).step()
            Loop(self.conn, FakeReader(), self.root, self.root, WorkerSettings(), lambda: NOW + DAY).step()
        self.assertEqual(out.getvalue().count("1 sheets with no plan queued"), 1)
        self.assertEqual(self.current(row)["status"], "ok")


if __name__ == "__main__":
    unittest.main()

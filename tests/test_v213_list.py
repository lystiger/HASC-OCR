"""v2.1.3 R4: the Hồ sơ list (Máy from rows, Cân, no uploader column). Made-up data only."""
import re
import unittest
from datetime import timedelta

from fastapi.testclient import TestClient

from hasc.db import create_user
from hasc.web.app import create_app
from hasc.web.office import get_office_sheets, machines_cell, weight_cell
from hasc.web.security import hash_password
from tests.weight_kit import NOW, PLAN_TIME, SENT, WeightDb


def machine_rows(*machines, net="49.7"):
    return [{"machine": m, "net_kg": net} for m in machines]


class OfficeList(WeightDb):
    def setUp(self):
        super().setUp()
        (self.root / "photos").mkdir()
        create_user(self.conn, "boss1", hash_password("pass"), role="boss", active=1)
        self.client = TestClient(create_app(db_path=self.db_path, photos_dir=self.root / "photos"))
        self.assertEqual(self.client.post("/api/login", json={"username": "boss1", "password": "pass"}).status_code, 200)

    def zalo(self, *rows, **kw):
        return self.sheet(*rows, machine="", **kw)

    def listed(self, **kw):
        return {s["id"]: s for s in get_office_sheets(self.conn, include_all_statuses=True, **kw)}

    def html(self, query=""):
        return self.client.get("/office/sheets/partial?status=all" + query).text

    # --- R4.1 ------------------------------------------------------------------------------------------------
    def test_a6_the_uploader_column_is_gone_and_a_weight_column_comes_before_the_action(self):
        self.sheet({})
        html = self.client.get("/office?status=all").text
        heads = re.findall(r"<th>(.*?)</th>", html[html.index("sheet-table"):html.index("</thead>")])
        self.assertEqual(heads, ["Máy", "Ngày", "Ca", "Trang", "Trạng thái", "Thời gian chờ", "Cân", "Thao tác"])
        self.assertNotIn("Trưởng ca tải lên", html)
        self.assertNotIn("c-uploader", html)

    # --- R4.3 ------------------------------------------------------------------------------------------------
    def test_a6_a_zalo_sheet_lists_its_row_machines_in_row_order_and_wears_the_zalo_tag(self):
        zalo, _ = self.zalo(*machine_rows("T6", "T6", "Máy Chia", "t 6"))
        own, _ = self.sheet({}, machine="T3", shift=2)
        listed = self.listed()
        self.assertEqual((listed[zalo]["machine_cell"], listed[zalo]["zalo"]), ("T6 · Máy Chia", True))
        self.assertEqual((listed[own]["machine_cell"], listed[own]["zalo"]), ("T3", False))
        html = self.html()
        self.assertEqual(html.count('<span class="tag">Zalo</span>'), 1)
        self.assertIn("T6 · Máy Chia", html)

    def test_a6_at_most_two_machines_then_a_count_and_a_dash_for_none(self):
        self.assertEqual(machines_cell(["T1", "T3", "T6", "Máy Chia"]), "T1 · T3 +2")
        self.assertEqual(machines_cell(["T1"]), "T1")
        sheet, _ = self.zalo({"machine": None})
        self.assertEqual(self.listed()[sheet]["machine_cell"], "—")

    def test_a6_the_machine_filter_finds_a_zalo_sheet_by_any_row_machine(self):
        zalo, _ = self.zalo(*machine_rows("T6", "Máy Chia"))
        own6, _ = self.sheet({}, machine="T6", shift=2)
        other, _ = self.sheet({}, machine="T1", shift=1, page_no=2)
        self.assertEqual(set(self.listed(machine="T6")), {zalo, own6})
        self.assertEqual(set(self.listed(machine="Máy Chia")), {zalo})
        self.assertEqual(set(self.listed(machine="T1")), {other})
        self.assertEqual(set(self.listed(machine="Zalo")), {zalo})
        self.assertEqual(set(self.listed(machine="T3")), set())
        self.assertIn(f'href="/office/sheets/{zalo}"', self.html("&machine=T6"))

    # --- R4.2 ------------------------------------------------------------------------------------------------
    def test_a6_the_weight_cell_counts_lech_rows_then_ok_then_pending_then_a_dash(self):
        self.plan({"kl": 49.7})
        bad, _ = self.sheet({"net_kg": "40"}, {"net_kg": "40"}, {"net_kg": "49.7"})
        good, _ = self.sheet({"net_kg": "49.7"}, shift=2)
        none, _ = self.sheet({"customer": None}, shift=1, page_no=2)
        waiting, _ = self.sheet({"net_kg": "49.7"}, shift=2, page_no=2)
        for sheet in (bad, good, none):
            self.check(sheet)
        self.conn.execute("INSERT INTO weight_recheck (sheet_id, requested_at) VALUES (?, ?)", (waiting, NOW.isoformat()))
        self.conn.commit()
        cells = {k: v["weight"] for k, v in self.listed().items()}
        self.assertEqual((cells[bad]["label"], cells[bad]["tone"]), ("2 lệch", "danger"))
        self.assertEqual(cells[good]["label"], "OK")
        self.assertEqual(cells[none]["label"], "—")
        self.assertEqual(cells[waiting]["label"], "Đang tính…")
        html = self.html()
        self.assertIn("2 lệch", html)
        self.assertIn("Đang tính…", html)

    def test_a6_a_queued_recheck_comes_after_existing_ok_and_lech_results(self):
        # spec order: N lệch, then OK, then Đang tính…: the stored result shows until the worker writes the new one
        self.assertEqual(weight_cell({"over": 0, "ok": 2, "pending": True})["label"], "OK")
        self.assertEqual(weight_cell({"over": 1, "ok": 2, "pending": True})["label"], "1 lệch")
        self.assertEqual(weight_cell({"over": 0, "ok": 0, "pending": True})["label"], "Đang tính…")

    def test_a6_maychia_rows_count_as_a_dash_and_never_as_lech(self):
        self.plan({"kl": 49.7})
        zalo, _ = self.zalo(*machine_rows("T6", "Máy Chia", "Máy Chia", net="80"))
        self.check(zalo)
        self.assertEqual(self.listed()[zalo]["weight"]["label"], "1 lệch")
        only, _ = self.zalo(*machine_rows("Máy Chia", net="80"), shift=2)
        self.check(only)
        self.assertEqual(self.listed()[only]["weight"]["label"], "—")

    def test_a6_a_row_check_older_than_the_newest_does_not_count(self):
        self.plan({"kl": 49.7})
        sheet, (row,) = self.sheet({"net_kg": "40"})
        self.check(sheet)
        self.set_cell(row, "net_kg", "49.7")
        self.check(sheet)
        self.assertEqual(self.listed()[sheet]["weight"]["label"], "OK")

    # --- R4.5 ------------------------------------------------------------------------------------------------
    def test_a6_the_list_query_count_does_not_grow_with_the_number_of_sheets(self):
        self.plan({"kl": 49.7})

        def queries():
            seen = []
            self.conn.set_trace_callback(seen.append)
            get_office_sheets(self.conn, include_all_statuses=True)
            self.conn.set_trace_callback(None)
            return len([q for q in seen if q.lstrip().upper().startswith("SELECT")])

        for page in range(1, 3):
            self.zalo(*machine_rows("T6", "Máy Chia"), page_no=page)
        few = queries()
        for page in range(3, 12):
            sheet, _ = self.zalo(*machine_rows("T6", "Máy Chia"), page_no=page)
            self.check(sheet)
        self.assertEqual(queries(), few)


if __name__ == "__main__":
    unittest.main()

"""Gate-turn R2: the office presses Đã đúng on a flagged date and shift (Acceptance 6, Pretest fixes F6, F7)."""
from tests.test_sheet_move import BADGE, OfficeCase
from tests.test_zalo_gate import front, vn

BUTTON = 'action="/office/sheets/{}/date-ok"'
BANNER = "Đã ghi nhận ngày / ca đúng"


class DateOk(OfficeCase):
    def press(self, role, sheet_id):
        return self.clients[role].post(f"/office/sheets/{sheet_id}/date-ok", follow_redirects=False)

    def events(self, sheet_id, action):
        return [tuple(r) for r in self.conn.execute(
            "SELECT user_id, new_value FROM events WHERE sheet_id = ? AND action = ?", (sheet_id, action))]

    def sheet_state(self, sheet_id):
        return tuple(self.conn.execute("SELECT * FROM sheets WHERE id = ?", (sheet_id,)).fetchone()), [
            tuple(r) for r in self.conn.execute("SELECT * FROM page_values WHERE sheet_id = ?", (sheet_id,))]

    def test_the_alert_has_the_button_and_pressing_it_clears_the_warning(self):
        sheet = self.unsure_sheet()
        page = self.clients["employee"].get(f"/office/sheets/{sheet}").text
        self.assertIn(BADGE, page)
        self.assertIn(BUTTON.format(sheet), page)
        self.assertIn("hoặc bấm Đã đúng", page)
        before = self.sheet_state(sheet)
        res = self.press("employee", sheet)
        self.assertEqual((res.status_code, res.headers["location"]), (303, f"/office/sheets/{sheet}?date_ok=1"))
        self.assertEqual(self.sheet_state(sheet), before, "no sheet data, status or version changes")
        self.assertEqual(self.events(sheet, "date_confirmed"), [(self.user_id("employee"), "19/10/2026 · Ca 1 · Trang 1")])
        self.assertEqual(self.events(sheet, "sheet_moved"), [])
        after = self.clients["employee"].get(f"/office/sheets/{sheet}?date_ok=1").text
        self.assertNotIn(BADGE, after)
        self.assertNotIn(BUTTON.format(sheet), after)
        self.assertIn(BANNER, after)
        self.assertIn("Đã kiểm tra ngày / ca", after)
        self.assertNotIn(BADGE, self.clients["employee"].get("/office?status=all&date=2026-10-19&shift=1").text)

    def user_id(self, role):
        return self.conn.execute("SELECT id FROM users WHERE username = ?", (role,)).fetchone()[0]

    def test_it_works_on_a_confirmed_sheet(self):
        sheet = self.unsure_sheet()
        with self.conn:
            self.conn.execute("UPDATE sheets SET status = 'reviewed' WHERE id = ?", (sheet,))
        page = self.clients["boss"].get(f"/office/sheets/{sheet}").text
        self.assertIn(BUTTON.format(sheet), page)
        self.assertNotIn("Lưu ngày / ca / tờ", page)
        before = self.sheet_state(sheet)
        self.assertEqual(self.press("boss", sheet).status_code, 303)
        self.assertEqual(self.sheet_state(sheet), before)
        self.assertEqual(len(self.events(sheet, "date_confirmed")), 1)
        self.assertNotIn(BADGE, self.clients["boss"].get(f"/office/sheets/{sheet}").text)

    def test_a_user_without_the_right_gets_403_and_no_event(self):
        sheet = self.unsure_sheet()
        self.assertEqual(self.press("operator", sheet).status_code, 403)
        self.assertEqual(self.clients["operator"].get(f"/office/sheets/{sheet}").status_code, 403)
        self.assertEqual(self.events(sheet, "date_confirmed"), [])
        self.assertIn(BADGE, self.clients["employee"].get(f"/office/sheets/{sheet}").text)

    def test_without_an_open_warning_it_records_nothing_and_pressing_twice_records_one(self):
        normal = self.deliver(vn(2026, 10, 19, 15, 30), sender="u-normal")
        self.batch(front(nets=("7", "7", "7")))
        sheet = self.inbox(normal)["sheet_id"]
        self.assertEqual(self.press("employee", sheet).status_code, 303)
        self.assertEqual(self.events(sheet, "date_confirmed"), [])
        flagged = self.unsure_sheet(minute=1, sender="u-flag")
        self.press("employee", flagged)
        self.press("employee", flagged)
        self.assertEqual(len(self.events(flagged, "date_confirmed")), 1)

    def test_a_missing_sheet_is_404(self):
        self.assertEqual(self.press("employee", 999).status_code, 404)

    def test_saving_the_move_form_with_the_same_values_clears_the_warning(self):
        sheet = self.unsure_sheet()
        before = self.sheet_state(sheet)
        res = self.move("employee", sheet, date="2026-10-19", shift="1", page="1")
        self.assertEqual((res.status_code, res.headers["location"]), (303, f"/office/sheets/{sheet}?moved=1"))
        self.assertEqual(self.events(sheet, "sheet_moved"), [])
        self.assertEqual(len(self.events(sheet, "date_confirmed")), 1)
        self.assertEqual(self.sheet_state(sheet), before)
        self.assertNotIn(BADGE, self.clients["employee"].get(f"/office/sheets/{sheet}").text)

    def test_saving_the_same_values_without_a_warning_records_nothing(self):
        sheet = self.unsure_sheet()
        self.move("employee", sheet, date="2026-10-18", shift="2", page="1")
        events = self.conn.execute("SELECT COUNT(*) FROM events WHERE sheet_id = ?", (sheet,)).fetchone()[0]
        self.move("employee", sheet, date="2026-10-18", shift="2", page="1")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM events WHERE sheet_id = ?", (sheet,)).fetchone()[0], events)

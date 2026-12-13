"""No browser-default file chooser: the Kế hoạch, correction and operator pages use the styled .file-pick group."""
import gc
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from hasc.db import create_sheet, create_user, get_connection
from hasc.web.app import create_app
from hasc.web.security import hash_password

XLSX_ACCEPT = ".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
STATIC = Path(__file__).resolve().parent.parent / "hasc" / "web" / "static"


class Pickers(HTMLParser):
    """Each file input with the chain of classes of the tags around it, and the .file-pick groups with their name line."""

    def __init__(self, html):
        super().__init__()
        self.stack = []
        self.inputs = []
        self.names = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        if tag == "input" and attrs.get("type") == "file":
            self.inputs.append((attrs, [c for _, cs in self.stack for c in cs]))
        if "file-pick__name" in classes:
            self.names.append(attrs)
        if tag not in ("input", "br", "img", "meta", "link"):
            self.stack.append((tag, classes))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break


class TestFilePickPages(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db_path = Path(self.tmp.name) / "test.db"
        self.app = create_app(db_path=db_path, photos_dir=Path(self.tmp.name) / "photos")
        conn = get_connection(db_path)
        create_user(conn, "emp", hash_password("pass"), role="employee", active=1)
        create_user(conn, "op", hash_password("pass"), role="operator", active=1)
        self.sheet_id = create_sheet(conn, form="BMMT01-2022/HASC", machine="T1", production_date="2026-11-06",
                                     shift=1, page_no=1, status="in_review", version=1)
        conn.close()
        self.emp, self.op = TestClient(self.app), TestClient(self.app)
        for client, name in ((self.emp, "emp"), (self.op, "op")):
            self.assertEqual(client.post("/api/login", json={"username": name, "password": "pass"}).status_code, 200)

    def tearDown(self):
        gc.collect()
        self.tmp.cleanup()

    def assertStyled(self, html, names):
        """Every file input lies inside a .file-pick__option button inside a .file-pick group, so none shows bare."""
        page = Pickers(html)
        self.assertEqual([attrs["name"] for attrs, _ in page.inputs], names)
        for attrs, around in page.inputs:
            self.assertIn("file-pick__option", around, attrs["name"])
            self.assertIn("file-pick", around, attrs["name"])
            self.assertNotIn("file-input", (attrs.get("class") or "").split())
        self.assertNotIn("file-input", html)
        return page

    def test_plans_page_has_a_styled_picker_with_the_same_field(self):
        html = self.emp.get("/office/plans").text
        page = self.assertStyled(html, ["file"])
        attrs, around = page.inputs[0]
        self.assertEqual(attrs["id"], "plan-file")
        self.assertEqual(attrs["accept"], XLSX_ACCEPT)
        self.assertIn("required", attrs)
        self.assertIn("file-pick--drop", around)
        self.assertEqual(page.names[0]["data-empty"], "Chưa chọn tệp")
        self.assertIn('for="plan-file"', html)
        self.assertIn("Chọn tệp", html)
        self.assertIn("Một tệp .xlsx, tối đa", html)
        self.assertIn("data-auto-submit", html)  # sent when picked; no disabled Tải lên waits (Lystiger 2026-12-13)
        self.assertNotRegex(html, r'<button[^>]*disabled[^>]*>Tải lên</button>')

    def test_correction_form_has_a_styled_picker_with_the_same_field(self):
        html = self.emp.get(f"/office/sheets/{self.sheet_id}").text
        self.assertIn(f'action="/office/sheets/{self.sheet_id}/excel"', html)
        page = self.assertStyled(html, ["file"])
        attrs, _ = page.inputs[0]
        self.assertEqual(attrs["id"], "correction-file")
        self.assertEqual(attrs["accept"], XLSX_ACCEPT)
        self.assertIn("required", attrs)
        self.assertEqual(page.names[0]["data-empty"], "Chưa chọn tệp")
        self.assertIn("Tải lên bản sửa", html)

    def test_operator_page_keeps_its_two_inputs_per_photo(self):
        html = self.op.get("/").text
        page = self.assertStyled(html, ["file_front", "file_front_saved", "file_back", "file_back_saved"])
        self.assertEqual([a["data-empty"] for a in page.names], ["Chưa chọn ảnh", "Chưa chọn ảnh"])
        self.assertEqual(html.count('capture="environment"'), 2)

    def test_the_name_script_lives_in_ui_js_only(self):
        for client, url in ((self.op, "/"), (self.emp, "/office/plans")):
            html = client.get(url).text
            self.assertIn("/static/js/ui.js", html)
            self.assertNotIn("Đã chọn:", html)
        script = (STATIC / "js" / "ui.js").read_text(encoding="utf-8")
        self.assertIn("Đã chọn: ", script)
        self.assertIn("file-pick--drop", script)


if __name__ == "__main__":
    unittest.main()

import gc
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from hasc.db import create_user, get_connection
from hasc.web.app import create_app
from hasc.web.forms import FORMS

LANDSCAPE = {"bao-cao-may-thoi", "bao-cao-may-thoi-cu"}  # the others print A4 portrait
from hasc.web.security import hash_password

STATIC = Path(__file__).resolve().parent.parent / "hasc" / "web" / "static"


class TestFormsCollection(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        (root / "photos").mkdir()
        self.app = create_app(db_path=root / "test.db", photos_dir=root / "photos")
        conn = get_connection(root / "test.db")
        self.clients = {}
        for role in ("operator", "employee", "boss", "admin"):
            create_user(conn, f"{role}_u", hash_password("pass"), role=role, active=1)
            client = TestClient(self.app)
            res = client.post("/api/login", json={"username": f"{role}_u", "password": "pass"})
            self.assertEqual(res.status_code, 200)
            self.clients[role] = client
        conn.close()

    def tearDown(self):
        gc.collect()  # Windows cannot delete a database file a leftover connection still holds
        self.temp_dir.cleanup()

    def test_collection_lists_every_form_with_its_preview(self):
        for role in ("employee", "boss", "admin"):
            res = self.clients[role].get("/office/forms")
            self.assertEqual(res.status_code, 200, role)
            for form in FORMS:
                if "roles" in form and role not in form["roles"]:
                    continue
                self.assertIn(f'href="{form.get("href") or "/office/forms/" + form["slug"]}"', res.text)
                self.assertIn(form["title"], res.text)
                self.assertTrue((STATIC / "img" / "forms" / f'{form["slug"]}.webp').is_file(), form["slug"])

    def test_each_form_page_prints_on_a4(self):
        for form in FORMS:
            if form.get("href"):  # the QR poster card opens a page that is not a print page of the library
                continue
            res = self.clients["employee"].get(f'/office/forms/{form["slug"]}')
            self.assertEqual(res.status_code, 200, form["slug"])
            paper = "landscape" if form["slug"] in LANDSCAPE else "portrait"
            self.assertIn("@page { size: A4 %s; margin: 0; }" % paper, res.text, form["slug"])
            self.assertIn('onclick="window.print()"', res.text)
            self.assertIn('href="/office/forms"', res.text)  # back to the collection
            self.assertNotIn("googleapis", res.text)  # the factory LAN has no internet

    def test_may_thoi_form_has_both_sides_and_the_clear_to_so_rule(self):
        html = self.clients["employee"].get("/office/forms/bao-cao-may-thoi").text
        self.assertIn("HASC-A1", html)
        self.assertIn("HASC-A2", html)
        self.assertIn("tờ thứ mấy / tổng số tờ của ca", html)
        self.assertNotIn("ghi cùng số cho cả 2 mặt", html)

    def test_unknown_form_is_404(self):
        self.assertEqual(self.clients["employee"].get("/office/forms/khong-co").status_code, 404)

    def test_operator_and_anonymous_are_refused(self):
        for path in ("/office/forms", "/office/forms/bao-cao-may-thoi"):
            self.assertIn(self.clients["operator"].get(path, follow_redirects=False).status_code, (302, 303, 403))
            self.assertIn(TestClient(self.app).get(path, follow_redirects=False).status_code, (302, 303, 401))

    def test_office_menu_links_to_the_collection(self):
        for role in ("employee", "boss", "admin"):
            self.assertIn('href="/office/forms"', self.clients[role].get("/office").text, role)

    def test_office_sidebar_has_collapse_controls(self):
        html = self.clients["employee"].get("/office").text
        self.assertIn('class="sidebar-collapse" data-sidebar-toggle hidden', html)
        self.assertIn('localStorage.getItem("hasc.sidebar")', html)
        # Collapsed, the rail keeps every item: each has an icon, and its name as a tooltip.
        self.assertIn('title="Hồ sơ"><svg class="nav-icon"', html)
        self.assertIn('title="Biểu mẫu in"><svg class="nav-icon"', html)


if __name__ == "__main__":
    unittest.main()

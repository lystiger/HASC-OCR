"""Carbon interaction system tests: shared button/icon/menu/uploader macros, tokens, and Kế hoạch list one-state rule."""
import gc
import re
import tempfile
import unittest
from pathlib import Path

from hasc.web.app import create_app
from tests import test_plan_page as plan_page
from tests.plan_kit import standard
from tests.test_plan_page import GOOD, RULE_LINES

STATIC = Path(__file__).resolve().parent.parent / "hasc" / "web" / "static"


class TestCarbonButtonMacros(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(gc.collect)
        app = create_app(db_path=Path(tmp.name) / "t.db", photos_dir=Path(tmp.name) / "p")
        self.env = app.state.templates.env
        self.m = self.env.get_template("_buttons.html").module

    def test_button_macro_renders_every_variant_and_size(self):
        for variant in ("primary", "secondary", "tertiary", "ghost", "danger", "danger-tertiary", "danger-ghost"):
            for size in ("sm", "md", "lg"):
                html = str(self.m.button("Lưu", variant=variant, size=size))
                self.assertIn(f'class="btn btn--{variant} btn--{size}"', html)
                self.assertTrue(html.endswith(">Lưu</button>"))

    def test_button_macro_with_icon_puts_icon_on_right_and_handles_disabled(self):
        html = str(self.m.button("Tải báo cáo", variant="primary", size="md", icon_name="download", disabled=True))
        self.assertIn("btn--has-icon", html)
        self.assertIn(" disabled>", html)
        self.assertLess(html.index("Tải báo cáo"), html.index("<svg"))
        self.assertIn('width="16" height="16"', html)

    def test_icon_button_macro_has_accessible_name_and_styled_tooltip(self):
        html = str(self.m.icon_button("search", "Tìm kiếm (sắp có)", tooltip="Tìm kiếm · sắp có", size="lg", tone="dark", aria_disabled=True))
        self.assertIn('class="icon-btn icon-btn--lg icon-btn--dark"', html)
        self.assertIn('aria-label="Tìm kiếm (sắp có)"', html)
        self.assertIn('data-tooltip="Tìm kiếm · sắp có"', html)
        self.assertIn('aria-disabled="true"', html)

    def test_overflow_and_menu_button_macros(self):
        tmpl = self.env.from_string(
            '{% from "_buttons.html" import overflow_menu, menu_button %}'
            '{% call overflow_menu(label="Thao tác", tooltip="Thao tác cho A", size="sm") %}<button class="menu-item menu-item--danger">Gỡ</button>{% endcall %}'
            '{% call menu_button("Tác vụ", variant="tertiary", size="md") %}<button class="menu-item">Thử lại</button>{% endcall %}'
        )
        html = tmpl.render()
        self.assertIn("cds-menu--overflow cds-menu--sm", html)
        self.assertIn('class="icon-btn icon-btn--sm icon-btn--light"', html)
        self.assertIn("icon--dots", html)
        self.assertIn("menu-item--danger", html)
        self.assertIn("cds-menu--button cds-menu--md", html)
        self.assertIn('class="btn btn--tertiary btn--md btn--has-icon"', html)
        self.assertIn("icon--chevron-down", html)

    def test_file_uploader_macro_renders_tertiary_picker_disabled_primary_and_limits(self):
        html = str(self.m.file_uploader(
            id="plan-file", name="file", heading="Tệp KHSX",
            description="Một tệp .xlsx, tối đa 20 MB", accept=".xlsx",
            picker_label="Chọn tệp", submit_label="Tải lên", submit_variant="primary",
            max_mb=20, extensions=".xlsx", dropzone=True,
        ))
        self.assertIn('data-max-mb="20"', html)
        self.assertIn('data-extensions=".xlsx"', html)
        self.assertIn("Tệp KHSX", html)
        self.assertIn("Một tệp .xlsx, tối đa 20 MB", html)
        self.assertIn("btn--tertiary btn--md file-pick__option", html)
        self.assertIn("data-uploader-trigger", html)
        self.assertIn("data-uploader-list", html)
        self.assertRegex(html, r'class="btn btn--primary btn--md cds-uploader__submit" disabled data-uploader-submit>Tải lên</button>')

    def test_auto_uploader_has_no_waiting_button_and_keeps_a_no_script_one(self):
        # Lystiger 2026-12-13: the KHSX file is sent when picked; no grey "Tải lên" waits under the drop zone.
        html = str(self.m.file_uploader(
            id="plan-file", name="file", heading="Tệp KHSX", description="Một tệp .xlsx, tối đa 20 MB",
            accept=".xlsx", submit_label="Tải lên", max_mb=20, extensions=".xlsx", dropzone=True, auto_submit=True,
        ))
        self.assertIn("data-auto-submit", html)
        self.assertNotIn("data-uploader-submit", html)
        self.assertNotIn("btn--tertiary", html)  # one picker: the drop zone's link, not a second button
        self.assertIn("data-uploader-trigger", html)
        outside = html.split("<noscript>")[0] + html.split("</noscript>")[-1]
        self.assertNotIn('type="submit"', outside)
        self.assertIn('type="submit"', html.split("<noscript>")[1])


class TestCarbonTokensCss(unittest.TestCase):
    def test_chip_recipe_removed_and_carbon_white_tokens_present(self):
        css = (STATIC / "css" / "app.css").read_text(encoding="utf-8")
        for forbidden in ("--btn-chip-", "--btn-radius", ".btn--confirm", ".btn--small"):
            self.assertNotIn(forbidden, css, forbidden)
        for token in (
            "--cds-button-primary: #0F62FE",
            "--cds-button-primary-hover: #0050E6",
            "--cds-button-primary-active: #002D9C",
            "--cds-button-secondary: #393939",
            "--cds-button-danger-primary: #DA1E28",
            "--cds-button-danger-hover: #B81921",
            "--cds-button-danger-active: #750E13",
            "--cds-button-disabled: #C6C6C6",
            "--cds-text-on-color-disabled: #8D8D8D",
            "--cds-background-hover: #E8E8E8",
            "--btn-height-sm: 2rem",
            "--btn-height-md: 2.5rem",
            "--btn-height-lg: 3rem",
        ):
            self.assertIn(token, css, token)


class TestPlansListOneStateRule(plan_page.PlanPageCase):
    def test_one_state_per_file_for_failed_open_clean_and_withdrawn(self):
        open_id = self.imported(RULE_LINES[9], standard(numbers=GOOD), role="admin", name="open.xlsx")
        clean_id = self.imported(standard(numbers=GOOD), role="admin", name="clean.xlsx")
        failed_id = self.conn.execute(
            "INSERT INTO plan_files (sha256, content, display_name, source, received_at, status, error) "
            "VALUES ('fail1', x'00', 'fail.xlsx', 'folder', '2026-12-11T03:00:00+00:00', 'failed', 'Tệp hỏng')").lastrowid
        self.conn.commit()
        withdrawn_id = self.imported(RULE_LINES[9], role="admin", name="withdrawn.xlsx")
        self.conn.execute("UPDATE plan_files SET status = 'withdrawn' WHERE id = ?", (withdrawn_id,))
        self.conn.commit()

        html = self.clients["admin"].get("/office/plans").text
        rows = {int(re.search(r'href="/office/plans/(\d+)"', row)[1]): row
                for row in re.findall(r"<tr class=.*?</tr>", html, re.S)}

        # Failed: Lỗi badge + error reason + ghost Thử lại + Xem link + ⋯ menu
        self.assertIn('class="badge badge--danger"', rows[failed_id])
        self.assertIn("cell-note", rows[failed_id])
        self.assertIn("tệp hỏng", rows[failed_id])
        self.assertIn("btn--ghost btn--sm", rows[failed_id])
        self.assertIn("Thử lại", rows[failed_id])
        self.assertEqual(rows[failed_id].count('class="badge '), 1)

        # Open lines on imported file: ONLY Cần xem lại N badge (not Đã nhập alongside it), count breakdown in tooltip
        self.assertIn('class="badge badge--warning"', rows[open_id])
        self.assertIn("Cần xem lại", rows[open_id])
        self.assertNotIn("Đã nhập", rows[open_id])
        self.assertIn('title="1 khớp · 1 cần xem lại"', rows[open_id])
        self.assertEqual(rows[open_id].count('class="badge '), 1)

        # Clean import (0 open lines): Đã nhập status text, zero badges
        self.assertIn('class="status-text status-text--success"', rows[clean_id])
        self.assertIn("Đã nhập", rows[clean_id])
        self.assertEqual(rows[clean_id].count('class="badge '), 0)

        # Withdrawn (even with open lines): Đã gỡ status text, zero badges
        self.assertIn('class="status-text status-text--neutral"', rows[withdrawn_id])
        self.assertIn("Đã gỡ", rows[withdrawn_id])
        self.assertNotIn("Cần xem lại", rows[withdrawn_id])
        self.assertEqual(rows[withdrawn_id].count('class="badge '), 0)


if __name__ == "__main__":
    unittest.main()

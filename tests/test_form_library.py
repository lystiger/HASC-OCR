"""v2.1.1 R1 and R2: the form library page (groups, badges, role filtering) and the five new print pages."""
import gc
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient
from PIL import Image, ImageChops
from pypdf import PdfReader

from hasc.db import create_user, get_connection
from hasc.web import forms
from hasc.web.app import create_app
from hasc.web.security import hash_password
from hasc.zalo.replies import receipt_text

ROOT = Path(__file__).resolve().parent.parent
PAPER = {  # slug: (sheets, width mm, height mm); one blank A4 per side
    "bao-cao-may-thoi": (2, 297, 210), "bao-cao-san-xuat-ngay": (1, 210, 297), "thong-tin-hat-dau-vao": (1, 210, 297),
    "bao-cao-may-thoi-cu": (2, 297, 210), "gui-anh-zalo": (1, 210, 297),
}


def library(html):
    """[(heading, [(title, href, status words, has status icon, note), ...]), ...] in page order."""
    out = []
    for group in re.findall(r'(?s)<section class="form-group".*?</section>', html):
        heading = re.search(r'class="form-group__title"[^>]*>([^<]+)<', group)[1]
        cards = []
        for card in re.findall(r'(?s)<a class="form-card".*?</a>', group):
            status = re.search(r'(?s)<p class="form-card__status">(.*?)</p>', card)[1]
            cards.append((
                re.search(r'class="form-card__title">([^<]+)<', card)[1],
                re.search(r'href="([^"]+)"', card)[1],
                re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", status)).strip(),
                "<svg" in status,
                "Dựng lại từ ảnh" in card,
            ))
        out.append((heading, cards))
    return out


class LibraryCase(unittest.TestCase):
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
            self.assertEqual(client.post("/api/login", json={"username": f"{role}_u", "password": "pass"}).status_code, 200)
            self.clients[role] = client
        conn.close()

    def tearDown(self):
        gc.collect()
        self.temp_dir.cleanup()


class Library(LibraryCase):
    def test_a1_employee_sees_four_in_dang_dung_and_one_in_mau_cu_each_with_its_status(self):
        for role in ("employee", "boss"):
            groups = library(self.clients[role].get("/office/forms").text)
            self.assertEqual([(h, len(c)) for h, c in groups], [("Đang dùng", 4), ("Mẫu cũ", 1)], role)
            for heading, cards in groups:
                for title, href, status, icon, _ in cards:
                    self.assertEqual(status, heading, title)
                    self.assertTrue(icon, f"{title}: the status has a progress-circle icon, not colour alone")

    def test_a1_admin_sees_the_qr_poster_card_in_dang_dung_and_nobody_else_does(self):
        groups = library(self.clients["admin"].get("/office/forms").text)
        self.assertEqual([(h, len(c)) for h, c in groups], [("Đang dùng", 5), ("Mẫu cũ", 1)])
        hrefs = [card[1] for card in groups[0][1]]
        self.assertIn("/ai/zalo/qr-poster", hrefs)
        for role in ("employee", "boss"):
            self.assertNotIn("/ai/zalo/qr-poster", self.clients[role].get("/office/forms").text, role)

    def test_a1_cards_open_their_print_pages_and_rebuilt_forms_say_so(self):
        groups = library(self.clients["employee"].get("/office/forms").text)
        cards = {title: card for _, cs in groups for title, *card in [(c[0], c[1], c[2], c[3], c[4]) for c in cs]}
        rebuilt = sorted(title for title, (_, _, _, note) in cards.items() if note)
        self.assertEqual(rebuilt, ["Báo cáo chi tiết máy thổi T1, T6, T2, T3", "Báo cáo sản xuất ngày", "Thông tin hạt đầu vào"])
        self.assertEqual(cards["Gửi ảnh qua Zalo"][0], "/office/forms/gui-anh-zalo")
        self.assertEqual(cards["Báo cáo chi tiết máy thổi"][3], False)  # HASC's own form: no "rebuilt" note

    def test_a1_headings_follow_dang_dung_sap_dung_mau_cu_and_an_empty_group_is_left_out(self):
        extra = {"slug": "sap", "title": "Biểu mẫu sắp có", "code": "", "version": "—", "summary": "x", "paper": "A4",
                 "status": "sap_dung", "origin": "hasc"}
        with mock.patch.object(forms, "FORMS", [*forms.FORMS, extra]):
            self.assertEqual([g["heading"] for g in forms.form_groups("employee")], ["Đang dùng", "Sắp dùng", "Mẫu cũ"])
        self.assertEqual([g["heading"] for g in forms.form_groups("employee")], ["Đang dùng", "Mẫu cũ"])
        only_old = [f for f in forms.FORMS if f["status"] == "mau_cu"]
        with mock.patch.object(forms, "FORMS", only_old):
            self.assertEqual([g["heading"] for g in forms.form_groups("employee")], ["Mẫu cũ"])

    def test_a1_status_icons_are_check_empty_circle_and_dashed(self):
        self.assertEqual(forms.STATUS_ICONS, {"dang_dung": "check", "sap_dung": "empty", "mau_cu": "dashed"})
        html = self.clients["employee"].get("/office/forms").text
        self.assertIn("status-icon--check", html)
        self.assertIn("status-icon--dashed", html)

    def test_a1_the_card_roles_default_to_whoever_may_open_the_page(self):
        self.assertTrue(all(forms.visible_to(f, "employee") for f in forms.FORMS if "roles" not in f))
        self.assertEqual([f["slug"] for f in forms.FORMS if not forms.visible_to(f, "employee")], ["zalo-qr-poster"])
        self.assertFalse(any(forms.visible_to(f, "operator") for f in forms.FORMS))

    def test_a1_the_qr_poster_has_no_print_page_here_and_operators_see_nothing(self):
        self.assertEqual(self.clients["admin"].get("/office/forms/zalo-qr-poster").status_code, 404)
        self.assertIn(self.clients["operator"].get("/office/forms", follow_redirects=False).status_code, (302, 303, 403))

    def test_a1_every_card_has_a_preview_made_from_the_blank_page_not_a_photo(self):
        previews = ROOT / "hasc" / "web" / "static" / "img" / "forms"
        for form in forms.FORMS:
            self.assertTrue((previews / f'{form["slug"]}.webp').is_file(), form["slug"])
        self.assertEqual(sorted(p.suffix for p in previews.iterdir()), [".webp"] * len(forms.FORMS))

    def test_a1_a_card_without_a_version_shows_no_version_text(self):
        html = self.clients["admin"].get("/office/forms").text
        metas = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", m)).strip()
                 for m in re.findall(r'(?s)<p class="form-card__meta">(.*?)</p>', html)]
        expected = [" · ".join(x for x in (f["code"], "" if f["version"] == "—" else f["version"], f["paper"]) if x)
                    for group in forms.GROUPS for f in forms.FORMS if f["status"] == group[0]]
        self.assertEqual(metas, expected)
        self.assertNotIn("không số bản", html)
        self.assertEqual(len(metas), len(forms.FORMS))


class PrintPages(LibraryCase):
    def test_a2_each_new_page_has_one_blank_sheet_per_side_and_its_own_page_rule(self):
        for slug, (sheets, width, height) in PAPER.items():
            html = self.clients["employee"].get(f"/office/forms/{slug}").text
            self.assertEqual(len(re.findall(r'<section class="sheet', html)), sheets, slug)
            rule = "@page { size: A4 %s; margin: 0; }" % ("landscape" if width > height else "portrait")
            self.assertIn(rule, html, slug)

    def test_a2_the_committed_print_previews_are_one_a4_page_per_side(self):
        for slug, (sheets, width, height) in PAPER.items():
            pdf = PdfReader(ROOT / "evidence" / "v2.1.1" / "forms" / f"{slug}.pdf")
            self.assertEqual(len(pdf.pages), sheets, slug)
            for page in pdf.pages:
                self.assertEqual((round(float(page.mediabox.width) / 72 * 25.4), round(float(page.mediabox.height) / 72 * 25.4)),
                                 (width, height), slug)

    def test_a2_the_zalo_card_has_the_four_steps_in_the_given_words_and_the_bots_own_receipt(self):
        html = self.clients["employee"].get("/office/forms/gui-anh-zalo").text
        words = [("Kết bạn bot", "Quét mã QR ở xưởng."), ("Chụp thẳng", "Cả tờ, đủ sáng, không che."),
                 ("Gửi ảnh", "Gửi vào chat với bot."), ("Chờ trả lời", "Bot nhắn")]
        positions = []
        for title, line in words:
            self.assertIn(f">{title}<", html)
            self.assertIn(line, html)
            positions.append(html.index(f">{title}<"))
        self.assertEqual(positions, sorted(positions))
        self.assertIn(f">{receipt_text(1)}<", html)  # the text the bot sends for one photo, not a copy of it
        self.assertEqual(receipt_text(1), "Đã nhận ảnh ✓")
        self.assertIn("Gửi cả mặt sau nếu có ghi.", html)

    def test_a2_daily_report_keeps_the_papers_words_machines_and_footer(self):
        html = self.clients["employee"].get("/office/forms/bao-cao-san-xuat-ngay").text
        for words in ("CÔNG TY TNHH HASC (VIỆT NAM)", "BÁO CÁO SẢN XUẤT NGÀY", "No: HASC281224", "Ngày sản xuất :",
                      "Khách hàng", "Khối lượng (kg)", "Hàng chờ xử lý(kg) số cuộn", "Phế phát sinh (kg)", "Ghi chú", "Ký xác nhận",
                      "TỔNG SẢN LƯỢNG NGÀY:", "TỔNG KHỐI CUỘN MÀNG:", "TỔNG SỐ CUỘN:", "TỔNG SẢN LƯỢNG TÚI :", "Xác nhận QLSX"):
            self.assertIn(words, html)
        self.assertEqual(html.count("Ca sản xuất:"), 2)
        self.assertEqual(re.findall(r'<td class="mc" rowspan="\d+">([^<]+)<', html), ["T1", "T6", "T2", "T3", "M1", "M2", "M3"] * 2)

    def test_a2_daily_report_machine_blocks_hold_the_papers_writing_lines_in_both_shifts(self):
        html = self.clients["employee"].get("/office/forms/bao-cao-san-xuat-ngay").text
        blocks = re.findall(r'<table class="blk".*?</table>', html, re.S)
        self.assertEqual(len(blocks), 2)
        for block in blocks:
            spans = [int(n) for n in re.findall(r'<td class="mc" rowspan="(\d+)"', block)]
            self.assertEqual(spans, [6, 3, 3, 2, 3, 2, 1])  # sub-rows per machine: T1 has 5 dotted lines, T6/T2/T3/M1/M2 fewer, M3 none
            rows = re.findall(r"<tr>(.*?)</tr>", block.split("<tbody>")[1], re.S)
            self.assertEqual(len(rows), sum(spans))
            for row in rows:  # four writing cells per row, a dotted line under all but the last row of a machine
                self.assertEqual(len(re.findall(r'<td class="ln[ "]', row)), 4)
            self.assertEqual(sum(1 for row in rows if 'class="ln end"' in row or 'class="ln nx end"' in row), 7)
            self.assertEqual(len(re.findall(r'<td rowspan="\d+"></td>', block)), 4 * 7)  # right-hand columns: one merged cell per machine
        self.assertIn("border-bottom: .2mm dotted var(--ink)", html)
        self.assertNotIn("repeating-linear-gradient", html)  # the old blurred grey band

    def test_a2_grain_input_page_has_two_tables_of_fifteen_rows_with_the_papers_labels(self):
        html = self.clients["employee"].get("/office/forms/thong-tin-hat-dau-vao").text
        self.assertEqual(html.count("Thông Tin Hạt Đầu Vào"), 2)  # one title per table
        for label in ("Mã Hạt", "Hạt Tái Trong", "Phế Băm Trong", "TRỘN ĐẦU :", "MÃ CT :", "MÁY TRỘN SỐ", "KHÁCH HÀNG",
                      "TỔNG LƯỢNG HẠT DÙNG", "Ngày sản xuất :", "Tên Nhân Viên :"):
            self.assertGreaterEqual(html.count(label), 2, label)
        self.assertIn("số lượng pha hạt", html)
        self.assertIn("số lần, số lượng pha hạt", html)
        self.assertIn("TỔNG KHỐI LƯỢNG  PHẾ HASC BĂM TẠO THÀNH HẠT", html)

    def test_a2_grain_input_total_box_spans_column_nine_and_the_total_column_on_the_rows_at_its_left(self):
        html = self.clients["employee"].get("/office/forms/thong-tin-hat-dau-vao").text
        tables = re.findall(r'<table class="hat">.*?</table>', html, re.S)
        self.assertEqual(len(tables), 2)  # the corner is the same in both blocks
        for table in tables:
            body = table.split("<tbody>")[1]
            rows = re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S)
            self.assertEqual(len(rows), 15 + 2 + 4 + 1)
            box_rows = rows[16:21]  # Phế Băm Trong, then Trộn đầu, Mã CT, Máy trộn số, Khách hàng
            for row in box_rows:
                self.assertEqual(len(re.findall(r"<td[ >]", row)), 1 + 8 + 1)  # label, columns 1-8, one cell over column 9 and the total
                self.assertRegex(row, r'<td colspan="2"[^>]*>(?:<span class="fillline"></span>)?(?:TỔNG LƯỢNG HẠT DÙNG)?</td>$')
            labels = [re.search(r"<td[^>]*>([^<]*)</td>", row).group(1) for row in box_rows]
            self.assertEqual(labels, ["Phế Băm Trong", "TRỘN ĐẦU :", "MÃ CT :", "MÁY TRỘN SỐ", "KHÁCH HÀNG"])
            self.assertEqual(table.count("TỔNG LƯỢNG HẠT DÙNG"), 1)  # one line, in the first box row
            self.assertIn('class="boxlab">TỔNG LƯỢNG HẠT DÙNG</td>', box_rows[0])
            self.assertEqual(table.count('class="fillline"'), 1)  # the short fill line, in the row under the writing row
            self.assertIn('class="fillline"', box_rows[2])
            self.assertNotIn('rowspan="5"', table)
        self.assertRegex(html, r"\.hat \.boxlab \{[^}]*font-weight: 700;[^}]*white-space: nowrap")

    def test_a2_old_blower_form_keeps_the_code_dates_and_both_sides(self):
        html = self.clients["employee"].get("/office/forms/bao-cao-may-thoi-cu").text
        for words in ("BÁO CÁO CHI TIẾT MÁY THỔI T1,T6,T2,T3", "Mã số: BMMT01-2022/HASC", "Ngày ban hành: 13/6/2023",
                      "Ngày hiệu lực: 15/6/2023", "Lần thứ: 02", "Tên Nhân Viên Trong Ca Sản Xuất", "Công thức hạt",
                      "Ca/ngày trộn hạt", "Cà bì", "Sau trừ bì", "Đầu thu 1(A)", "Đầu thu 2(B)", "MÀNG ỐNG", "BÁO CÁO XÉN HÀNG",
                      "Thời gian sản xuất", "Định lượng", "KL đã trừ", "Hàng xén", "Hàng OK"):
            self.assertIn(words, html)

    def test_a2_one_black_and_white_logo_file_serves_every_print_page(self):
        logo = ROOT / "hasc" / "web" / "static" / "img" / "hasc-logo-bw.webp"
        self.assertTrue(logo.is_file())
        with Image.open(logo) as image:
            red, green, blue = image.convert("RGB").split()
            self.assertIsNone(ImageChops.difference(red, green).getbbox())
            self.assertIsNone(ImageChops.difference(red, blue).getbbox())
        shown = {"bao-cao-may-thoi": 2, "bao-cao-may-thoi-cu": 1, "thong-tin-hat-dau-vao": 1}
        for slug in PAPER:
            html = self.clients["employee"].get(f"/office/forms/{slug}").text
            body = re.sub(r'<link rel="icon"[^>]*>', "", html)  # the tab icon may stay the colour logo
            self.assertNotIn("logo.webp", body.replace("hasc-logo-bw.webp", ""), slug)
            self.assertNotIn("data:image", html, slug)
            self.assertEqual(body.count('src="/static/img/hasc-logo-bw.webp"'), shown.get(slug, 0), slug)
        self.assertEqual(self.clients["employee"].get("/static/img/hasc-logo-bw.webp").status_code, 200)

    def test_a2_the_serif_pages_use_the_bundled_tinos_first(self):
        client = self.clients["employee"]
        html = client.get("/office/forms/bao-cao-san-xuat-ngay").text
        self.assertRegex(html, r'--font-serif: "Tinos", "Times New Roman"')
        fonts = sorted(set(re.findall(r'url\("(/static/fonts/tinos-[^"]+\.woff2)"\)', html)))
        self.assertEqual([f.rsplit("/", 1)[1] for f in fonts],
                         [f"tinos-{subset}-{weight}.woff2" for subset in ("latin", "symbols", "vietnamese") for weight in (400, 700)])
        for font in fonts:
            self.assertEqual(client.get(font).status_code, 200, font)
        self.assertTrue((ROOT / "hasc" / "web" / "static" / "fonts" / "tinos-LICENSE.txt").is_file())

    def test_a2_old_blower_body_rows_are_thin_solid_lines(self):
        html = self.clients["employee"].get("/office/forms/bao-cao-may-thoi-cu").text
        rule = re.search(r"\.body tbody td \{[^}]*\}", html)[0]
        self.assertIn("border-bottom: .15mm solid", rule)
        self.assertNotIn("dotted", rule)

    def test_a2_f01_the_qr_poster_prints_the_black_and_white_logo(self):
        html = self.clients["admin"].get("/ai/zalo/qr-poster").text
        body = re.sub(r'<link rel="icon"[^>]*>', "", html)  # the tab icon may stay the colour logo
        self.assertEqual(body.count('src="/static/img/hasc-logo-bw.webp"'), 1)
        self.assertNotIn("logo.webp", body.replace("hasc-logo-bw.webp", ""))

    def test_a2_the_qr_posters_print_rule_keeps_its_own_margin_on_the_paper(self):
        # A4 is 794 px wide, so the phone rule (max-width: 820px, padding 1.25rem = 5.3 mm) also applies when printing.
        html = self.clients["admin"].get("/ai/zalo/qr-poster").text
        printed = html[html.index("@media print"):]
        padding = re.search(r"\.poster \{[^}]*padding: (\d+)mm (\d+)mm", printed)
        self.assertIsNotNone(padding)
        self.assertGreaterEqual(min(int(x) for x in padding.groups()), 6)

    def test_a6_the_library_intro_leaves_two_sided_printing_to_the_two_sided_pages(self):
        html = self.clients["employee"].get("/office/forms").text
        intro = re.search(r'(?s)<p class="page-header__sub">(.*?)</p>', html)[1]
        self.assertEqual(intro, "Chọn biểu mẫu, bấm In. Trong hộp thoại in: khổ A4, tỉ lệ 100%.")
        two_sided = {f["slug"] for f in forms.FORMS if "in 2 mặt" in f["paper"]}
        self.assertEqual(two_sided, {"bao-cao-may-thoi", "bao-cao-may-thoi-cu"})
        for slug in PAPER:
            page = self.clients["employee"].get(f"/office/forms/{slug}").text
            self.assertEqual("lật theo cạnh ngắn" in page, slug in two_sided, slug)

    def test_a2_old_blower_back_matches_the_blank_back_photo(self):
        html = self.clients["employee"].get("/office/forms/bao-cao-may-thoi-cu").text
        front, back = html.split('aria-label="Mẫu cũ lần 02, mặt sau"')
        front_rows, back_rows = (len(re.findall(r"<tr>(?:<td[^>]*></td>){22}</tr>", part)) for part in (front, back))
        self.assertEqual((front_rows, back_rows), (29, 29))  # counted on the photo: 29 body rows
        self.assertEqual(len(re.findall(r"<col ", back)), 22)
        self.assertIn("Khổ ống / mm", back)
        self.assertNotIn("Khổ rộng", back)
        self.assertIn("Khổ rộng / mm", front)  # the front paper says Khổ rộng
        for words in ("Thời gian sản xuất", "Từ", "Tổng KL", "Hàng xén", "Hàng OK", "Dài/m", "Khối lượng-Kg", "KL đã trừ"):
            self.assertIn(words, back)
        header = re.search(r"(?s)<thead>(.*?)</thead>", back)[1]
        self.assertEqual(len(re.findall(r'class="cut"', header)), 3)  # beside Thời gian sản xuất, and the two blank cells under Hàng OK
        self.assertRegex(header, r'<th colspan="6" class="g heavy">Hàng OK</th>')
        self.assertRegex(html, r"\.back \.body tbody td \{[^}]*border-bottom: \.2mm dotted")  # fine dotted lines on the back only
        self.assertIn("border-bottom: .15mm solid", re.search(r"\.body tbody td \{[^}]*\}", html)[0])  # the front stays thin solid

    def test_a3_the_side_by_side_images_stay_out_of_git(self):
        self.assertIn("evidence/v2.1.1/compare/", (ROOT / ".gitignore").read_text().splitlines())
        photos = [p for p in (ROOT / "hasc").rglob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".heic")]
        self.assertEqual(photos, [])  # no reference photo or crop of one inside the application


if __name__ == "__main__":
    unittest.main()

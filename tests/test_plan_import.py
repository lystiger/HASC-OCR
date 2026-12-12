"""KHSX import, slice 1 (spec r4; criteria 2 and 3): read the workbook and check each line, with made-up plans only."""
import dataclasses
import io
import re
import zipfile
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from hasc import plan_import
from hasc.plan_import import (LIMITS, PlanImportError, check_line, family, parse_number, parse_workbook, plan_time,
                              total_kl_off)
from tests.plan_kit import (HEADER_ROW, KL_FORMULA, SAVED, SONG_SAO_HEADER, STANDARD_HEADER, Formula, month_rows,
                            numbers, plan_xlsx, rewrite, song_sao, standard, workbook)

UTC = timezone.utc


def read(*lines, **kw):
    return parse_workbook(plan_xlsx(*lines, **kw))


def make(note=None, layout="standard", **over):
    """A line built directly from numbers (None: an empty cell), for the rule tests."""
    base = dict(thickness=45, width=1200, per_core=1, metres=1005, rolls=10, total_metres=10000, kl=49.7, total_kl=497)
    values = {**base, **over}
    texts = {name: plan_import.kg_text(value) for name, value in values.items() if value is not None}
    return plan_import.Line("KHSX 12.26", 12, layout, "T1", note=note, texts=texts, values=values)


class Reading(unittest.TestCase):
    """Criterion 2: a generated workbook with formulas and the values saved beside them."""

    def setUp(self):
        self.parsed = read(
            standard(),
            standard(machine="T6", customer="Công ty Đông Á", numbers=numbers(thickness="1.200", width=1200.5, kl=13.5,
                                                                              metres="3.686,67", rolls="3.686,67")),
            standard(machine="M2", customer=None, received=datetime(2026, 11, 14), numbers=numbers(kl=60), note="ghi"),
            ["Tổng cộng", "ghi chú không có máy"],
            standard(machine="T12", numbers=numbers(thickness=40, width=900)),
            song_sao_lines=[song_sao(), song_sao(machine="T3", customer=None), ["", "  ", None]])
        self.lines = {(line.sheet, line.row): line for line in self.parsed.lines}

    def test_every_number_of_a_line_is_stored_exactly_with_its_sheet_and_row(self):
        first = self.lines["KHSX 12.26", 12]
        self.assertEqual((first.layout, first.machine), ("standard", "T1"))
        self.assertEqual(first.values, {"thickness": 45, "width": 1200, "per_core": 1, "metres": 1005, "rolls": 10,
                                        "total_metres": 10000, "kl": 49.7, "total_kl": 497})
        self.assertEqual(first.texts, {"thickness": "45", "width": "1200", "per_core": "1", "metres": "1005",
                                       "rolls": "10", "total_metres": "10000", "kl": "49,7", "total_kl": "497"})
        self.assertEqual((first.customer, first.customer_key, first.order_date, first.core, first.code, first.product),
                         ("ACME", "acme", "14.10", "thêm", "CT101", "PE trong"))
        self.assertEqual([key for key in self.lines if key[0] == "KHSX 12.26"],
                         [("KHSX 12.26", 12), ("KHSX 12.26", 13), ("KHSX 12.26", 14), ("KHSX 12.26", 16)])

    def test_a_float_that_is_not_short_is_stored_as_saved_not_rounded(self):
        value = 49.687199999999997
        line = read(standard(numbers=numbers(kl=Formula(KL_FORMULA, value)))).lines[0]
        self.assertEqual(line.values["kl"], value)

    def test_the_value_saved_beside_a_formula_is_read_and_the_formula_is_never_evaluated(self):
        line = read(standard(numbers=numbers(kl=Formula("=1+1", 49.7)))).lines[0]
        self.assertEqual((line.values["kl"], line.kl_formula), (49.7, "=1+1"))

    def test_the_kl_formula_text_is_stored_and_a_typed_kl_has_none(self):
        self.assertEqual(self.lines["KHSX 12.26", 12].kl_formula, KL_FORMULA)
        self.assertIsNone(self.lines["KHSX 12.26", 14].kl_formula)
        self.assertEqual(self.lines["KHSX 12.26", 14].values["kl"], 60)

    def test_text_cells_follow_the_number_rules(self):
        line = self.lines["KHSX 12.26", 13]
        self.assertEqual((line.texts["thickness"], line.values["thickness"]), ("1.200", 1200))
        self.assertEqual((line.texts["metres"], line.values["metres"]), ("3.686,67", 3686.67))
        self.assertEqual(line.values["width"], 1200.5)
        self.assertEqual(line.values["kl"], 13.5)
        self.assertEqual(line.customer, "Công ty Đông Á")

    def test_number_marks_table(self):
        for written, expected in (("1.200", 1200), ("11.000", 11000), ("3686,67", 3686.67), ("3.686,67", 3686.67),
                                  ("13,5", 13.5), ("0", 0), ("45", 45), ("1.234.567", 1234567),
                                  ("0.92", None), ("1.2", None), ("12.34", None), ("1,2,3", None),
                                  ("0.925", None), ("1000.000", None), ("1.2000", None), ("", None), ("x", None)):
            with self.subTest(written):
                self.assertEqual(parse_number(written), expected)

    def test_an_unreadable_text_cell_is_null_and_keeps_its_text(self):
        line = read(standard(numbers=numbers(width="khổ ?"))).lines[0]
        self.assertEqual((line.values["width"], line.texts["width"]), (None, "khổ ?"))
        self.assertEqual(check_line(line), plan_import.Check("ask", 2, "không đọc đủ cột"))

    def test_an_empty_cell_is_null_with_no_text(self):
        line = read(standard(numbers=numbers(total_metres=None))).lines[0]
        self.assertEqual((line.values["total_metres"], line.text("total_metres")), (None, None))

    def test_only_the_newest_month_sheet_and_song_sao_are_read(self):
        self.assertEqual({sheet.name for sheet in self.parsed.sheets}, {"KHSX 12.26", "khsx song sao"})
        self.assertEqual({line.customer for line in self.parsed.lines} - {None}, {"ACME", "Công ty Đông Á"})
        for line in self.parsed.lines:
            self.assertNotIn("OLDCO", str(line))
            self.assertNotIn("ARCHIVECO", str(line))

    def test_the_newest_month_is_by_year_then_month_whatever_the_case_and_spaces(self):
        def one(customer):
            return month_rows(standard(customer=customer))

        sheets = {"KHSX 12.26": one("A"), " khsx  01.27 ": one("B"), "KHSX 02.27": one("C"), "KHSX 11.27x": one("D"),
                  "KHSX 13.28": one("E"), "KHSX 12.25": one("F"), "Ghi chú": {1: ["x"]}}
        parsed = parse_workbook(workbook(sheets))
        self.assertEqual([(s.name, [l.customer for l in parsed.lines]) for s in parsed.sheets], [("KHSX 02.27", ["C"])])
        sheets.pop("KHSX 02.27")
        self.assertEqual(parse_workbook(workbook(sheets)).sheets[0].name, " khsx  01.27 ")

    def test_a_single_digit_month_is_a_month(self):
        parsed = parse_workbook(workbook({"KHSX 9.26": month_rows(standard()), "KHSX 12.25": month_rows(standard())}))
        self.assertEqual(parsed.sheets[0].name, "KHSX 9.26")

    def test_no_month_sheet_fails_the_import(self):
        for names in ({"khsx song sao": month_rows(song_sao(), header=SONG_SAO_HEADER)}, {"Ghi chú": {1: ["x"]}},
                      {"KHSX 13.26": month_rows(standard()), "KHSX 00.26": month_rows(standard())}):
            with self.subTest(list(names)), self.assertRaisesRegex(PlanImportError, "Không tìm thấy trang KHSX tháng"):
                parse_workbook(workbook(names))

    def test_a_row_without_a_machine_is_skipped_and_counted(self):
        month = next(sheet for sheet in self.parsed.sheets if sheet.name == "KHSX 12.26")
        self.assertEqual(month.skipped, 1)  # row 15; the title rows are above the header, an empty row counts for nothing
        song = next(sheet for sheet in self.parsed.sheets if sheet.name == "khsx song sao")
        self.assertEqual(song.skipped, 0)
        self.assertEqual(self.parsed.skipped, 1)

    def test_machine_names_are_t_or_m_and_digits(self):
        rows = [standard(machine=name) for name in ("T1", "M2", "T10", "T", "TOTAL", "t1", "X3", "T1 ", "Máy T1")]
        parsed = read(*rows)
        self.assertEqual([line.machine for line in parsed.lines], ["T1", "M2", "T10", "T1"])
        self.assertEqual(parsed.skipped, 5)

    def test_blank_rows_between_lines_keep_the_real_row_numbers(self):
        rows = month_rows(standard(), first=12)
        rows[15] = standard(machine="T6")
        rows[20] = standard(machine="T2")
        parsed = parse_workbook(workbook({"KHSX 12.26": rows}))
        self.assertEqual([(line.machine, line.row) for line in parsed.lines], [("T1", 12), ("T6", 15), ("T2", 20)])

    def test_a_sheet_that_declares_a_wrong_size_is_read_to_its_last_row(self):
        data = plan_xlsx(standard(), standard(machine="T6"), standard(machine="T2"))
        out = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(out, "w") as target:
            for item in source.infolist():
                body = source.read(item.filename)
                if item.filename.startswith("xl/worksheets/"):
                    body = re.sub(rb'<dimension ref="[^"]*" ?/>', b'<dimension ref="A1:B2"/>', body)
                target.writestr(item, body)
        self.assertEqual([line.machine for line in parse_workbook(out.getvalue()).lines], ["T1", "T6", "T2"])

    def test_rows_above_the_header_are_not_lines_and_not_skipped(self):
        rows = {3: ["T1", "ACME", None, None, None, None, 45, 1200], **month_rows(standard())}
        parsed = parse_workbook(workbook({"KHSX 12.26": rows}))
        self.assertEqual((len(parsed.lines), parsed.skipped), (1, 0))

    def test_columns_are_found_by_header_text_not_by_letter(self):
        def widen(row):
            return [row[0], "extra", *row[1:]]

        rows = month_rows(standard(), header=widen(STANDARD_HEADER))
        rows[12] = widen(standard())
        line = parse_workbook(workbook({"KHSX 12.26": rows})).lines[0]
        self.assertEqual((line.values["thickness"], line.values["kl"], line.customer), (45, 49.7, "ACME"))

    def test_the_header_may_be_on_any_row_up_to_30_and_texts_may_have_spaces_and_line_breaks(self):
        header = [" MÁY ", "Khách  hàng", "Ngày\nnhận", "Loại", "CT\n Mã số", "LÕI", "DÀY\n mic", " Rộng\n/mm",
                  "Số Cuộn/1\nlươt", "Chạy số\n mét", "SỐ  CUỘN", "Tổng\nmét", "KL/cuộn", "Tổng KL (kg)", "NOTE"]

        def header_at(number):
            return parse_workbook(workbook({"KHSX 12.26": {number: header, number + 1: standard(note="n")}}))

        line = header_at(30).lines[0]
        self.assertEqual((line.row, line.values["rolls"], line.note, line.core), (31, 10, "n", "thêm"))
        self.assertEqual(header_at(1).lines[0].row, 2)
        with self.assertRaisesRegex(PlanImportError, r"Không tìm thấy dòng tiêu đề \(Máy, Dày\) ở trang KHSX 12.26"):
            header_at(31)

    def test_a_title_cell_that_starts_with_day_is_not_the_header(self):
        rows = month_rows(standard())
        rows[4] = ["Dày mic chuẩn"]
        self.assertEqual(parse_workbook(workbook({"KHSX 12.26": rows})).lines[0].row, 12)

    def test_a_missing_required_column_fails_the_import_and_names_it(self):
        for name, label in (("Rộng", "Rộng"), ("KL/cuộn", "KL/cuộn"), ("Chạy số", "Chạy số mét"),
                            ("Tổng\nmét", "Tổng mét"), ("Số cuộn", "Số cuộn"), ("Tổng KL", "Tổng KL"),
                            ("Số Cuộn/1", "Số cuộn/1 lượt")):
            header = [cell for cell in STANDARD_HEADER if not cell.startswith(name)] if name != "Số cuộn" else \
                [cell for cell in STANDARD_HEADER if cell != "Số cuộn"]
            with self.subTest(name):
                self.assertLess(len(header), len(STANDARD_HEADER))
                with self.assertRaises(PlanImportError) as raised:
                    parse_workbook(workbook({"KHSX 12.26": month_rows(standard(), header=header)}))
                self.assertIn(f"«{label}»", str(raised.exception))
                self.assertIn("KHSX 12.26", str(raised.exception))

    def test_a_header_without_the_machine_or_the_thickness_is_no_header(self):
        for name in ("Máy", "Dày\nmic"):
            header = [cell for cell in STANDARD_HEADER if cell != name]
            with self.subTest(name), self.assertRaisesRegex(PlanImportError, r"Không tìm thấy dòng tiêu đề \(Máy, Dày\)"):
                parse_workbook(workbook({"KHSX 12.26": month_rows(standard(), header=header)}))

    def test_the_other_optional_columns_may_be_missing(self):
        header = [cell for cell in STANDARD_HEADER if cell not in ("Khách hàng", "Note", "Lõi", "Corona")]
        rows = month_rows(header=header)
        rows[12] = ["T1", None, None, None, 45, 1200, 1, 1005, 10, 10000, 49.7, 497]
        line = parse_workbook(workbook({"KHSX 12.26": rows})).lines[0]
        self.assertEqual((line.customer, line.customer_key, line.note, line.core), (None, None, None, None))

    def test_a_corrupt_or_foreign_file_raises(self):
        for data in (b"PK\x03\x04 not a zip", b"%PDF-1.4", b"", plan_xlsx(standard())[:200]):
            with self.subTest(data[:8]), self.assertRaises(Exception):
                parse_workbook(data)

    def test_an_order_date_cell_is_shown_as_a_date(self):
        self.assertEqual(self.lines["KHSX 12.26", 14].order_date, "14/11/2026")
        self.assertEqual(self.lines["KHSX 12.26", 12].order_date, "14.10")

    def test_a_blank_customer_cell_is_null(self):
        line = self.lines["KHSX 12.26", 14]
        self.assertEqual((line.customer, line.customer_key), (None, None))

    def test_customer_key_is_the_name_as_written_folded_and_spaces_collapsed(self):
        for written, name, key in (("Vin Fast", "Vin Fast", "vin fast"), ("VINFAST", "VINFAST", "vinfast"),
                                   ("Vin   Fast", "Vin Fast", "vin fast")):
            line = read(standard(customer=written)).lines[0]
            self.assertEqual((line.customer, line.customer_key), (name, key))


class NotCalculated(unittest.TestCase):
    """A formula with no value saved beside it: the file was not saved by Excel."""

    def test_a_formula_without_a_saved_value_is_rule_2_with_its_own_reason(self):
        for over in ({"kl": Formula(KL_FORMULA)}, {"metres": Formula("=(L/K)+20")}, {"thickness": Formula("=A1")},
                     {"width": Formula("=B1")}, {"rolls": Formula("=C1")}, {"total_metres": Formula("=D1")}):
            with self.subTest(list(over)):
                line = read(standard(numbers=numbers(**over))).lines[0]
                self.assertEqual(line.uncalculated, tuple(over))
                self.assertEqual(check_line(line), plan_import.Check("ask", 2, "tệp chưa được Excel tính lại"))

    def test_the_formula_text_is_still_stored(self):
        line = read(standard(numbers=numbers(kl=Formula(KL_FORMULA)))).lines[0]
        self.assertEqual((line.kl_formula, line.values["kl"], line.text("kl")), (KL_FORMULA, None, None))

    def test_an_uncalculated_total_kl_does_not_ask_about_the_line(self):
        line = read(standard(numbers=numbers(total_kl=Formula("=G*L")))).lines[0]
        self.assertEqual((line.uncalculated, check_line(line).rule), (("total_kl",), 5))

    def test_a_calculated_workbook_has_no_uncalculated_cell(self):
        self.assertEqual(read(standard(), song_sao_lines=[song_sao()]).lines[0].uncalculated, ())

    def test_the_title_cell_today_is_not_a_line_and_matters_to_nothing(self):
        self.assertEqual(len(read(standard()).lines), 1)  # C7 is =TODAY() with no value, above the header


class SongSao(unittest.TestCase):
    def setUp(self):
        self.parsed = read(standard(), song_sao_lines=[song_sao(), song_sao(machine="T3", customer=None, numbers=(
            30, Formula("=K+L", 1000), 1, 1000, 2, 27.5, 55)), song_sao(machine="T4", numbers=(
                30, 1000, 1, 1000, 2, Formula("=G*I*0.93*N*0.000001"), 55))])
        self.song = [line for line in self.parsed.lines if line.layout == "song_sao"]

    def test_the_width_is_the_unlabelled_column_right_of_ong_rong(self):
        first = self.song[0]
        self.assertEqual(first.values["width"], 1000)
        self.assertEqual({name: first.values[name] for name in ("thickness", "per_core", "metres", "rolls", "kl", "total_kl")},
                         {"thickness": 30, "per_core": 1, "metres": 1000, "rolls": 2, "kl": 27.9, "total_kl": 55.8})
        self.assertIsNone(first.values["total_metres"])

    def test_the_machine_is_in_the_stt_column_and_the_layout_is_song_sao(self):
        self.assertEqual([(line.sheet, line.row, line.machine, line.layout) for line in self.song],
                         [("khsx song sao", 12, "T6", "song_sao"), ("khsx song sao", 13, "T3", "song_sao"),
                          ("khsx song sao", 14, "T4", "song_sao")])

    def test_a_blank_customer_cell_is_null(self):
        self.assertEqual((self.song[1].customer, self.song[1].customer_key), (None, None))

    def test_the_kl_formula_and_checks(self):
        self.assertEqual(self.song[0].kl_formula, "=G*I*0.93*N*0.000001")
        self.assertEqual(check_line(self.song[0]), plan_import.Check("ok", 5))
        self.assertEqual(check_line(self.song[1]), plan_import.Check("ok", 5))
        self.assertEqual(check_line(self.song[2]).rule, 2)  # its KL formula was never calculated

    def test_the_width_column_moves_with_the_header(self):
        header = [cell for cell in SONG_SAO_HEADER]
        header.insert(7, "Ống Dài")  # the 'Ống Rộng' header is now in I and the width in J
        rows = month_rows(header=header)
        rows[12] = [*song_sao()[:7], "Ống", *song_sao()[7:]]
        parsed = parse_workbook(workbook({"KHSX 12.26": month_rows(standard()), "khsx song sao": rows}))
        self.assertEqual(parsed.lines[1].values["width"], 1000)

    def test_a_song_sao_header_without_ong_rong_or_a_required_column_fails(self):
        for drop in ("Ống\nRộng", "Chạy số cuộn", "KL/1 cuộn", "Dày\nmic"):
            header = [cell for cell in SONG_SAO_HEADER if cell != drop]
            with self.subTest(drop), self.assertRaisesRegex(PlanImportError, "Thiếu cột|Không tìm thấy dòng tiêu đề \\(STT, Dày\\)"):
                parse_workbook(workbook({"KHSX 12.26": month_rows(standard()), "khsx song sao": month_rows(header=header)}))

    def test_the_sheet_name_is_matched_case_insensitively_and_may_be_absent(self):
        parsed = parse_workbook(workbook({"KHSX 12.26": month_rows(standard()),
                                          "  KHSX  Song SAO": month_rows(song_sao(), header=SONG_SAO_HEADER)}))
        self.assertEqual([s.layout for s in parsed.sheets], ["standard", "song_sao"])
        self.assertEqual([s.layout for s in read(standard()).sheets], ["standard"])

    def test_a_song_sao_sheet_alone_does_not_make_a_plan(self):
        with self.assertRaises(PlanImportError):
            parse_workbook(workbook({"khsx song sao": month_rows(song_sao(), header=SONG_SAO_HEADER)}))


class MergedAndReferenced(unittest.TestCase):
    """Criterion 2 on a real workbook's shape: vertically merged cells and a KL formula that points at another row."""

    PAIR = (None, 1000, 1, 1000, 2, Formula("=G12*I13*0.93*N13*0.000001", 65.1), 130.2)
    BASE = (70, 1000, 1, 1000, 2, Formula("=G12*I12*0.93*N12*0.000001", 65.1), 130.2)

    def song(self, *lines, merges=None):
        rows = [song_sao(machine="T6", customer="ACME", numbers=self.BASE), *lines]
        parsed = parse_workbook(plan_xlsx(standard(), song_sao_lines=rows,
                                          merges={"khsx song sao": merges} if merges else None))
        return {line.row: line for line in parsed.lines if line.layout == "song_sao"}

    def test_criterion_2_a_cell_inside_a_merged_range_takes_the_top_left_value_in_every_column(self):
        parsed = read(
            standard(customer="ACME", received="14.10", product="PE trong", code="CT101", note="ghi 1"),
            standard(machine="T2", customer=None, received=None, product=None, code=None, note=None),
            ["Cộng tháng"],
            standard(machine="T3", customer="BETA"),
            standard(machine="T4", customer=None),
            merges={"KHSX 12.26": ["B12:B13", "C12:C13", "D12:D13", "E12:E13", "O12:O13", "A14:P14"]})
        lines = {line.row: line for line in parsed.lines}
        self.assertEqual(sorted(lines), [12, 13, 15, 16])
        second = lines[13]
        self.assertEqual((second.machine, second.customer, second.customer_key, second.order_date, second.product,
                          second.code, second.note), ("T2", "ACME", "acme", "14.10", "PE trong", "CT101", "ghi 1"))
        self.assertEqual(check_line(second), plan_import.Check("ok", 5))
        self.assertEqual((lines[15].customer, lines[16].customer), ("BETA", None))  # outside every range

    def test_criterion_2_a_full_row_merge_is_not_a_line_and_is_counted_as_skipped(self):
        parsed = read(standard(), ["Tổng kết tuần"], standard(machine="T3", customer="BETA"),
                      merges={"KHSX 12.26": ["A13:P13"]})
        self.assertEqual([(line.row, line.customer) for line in parsed.lines], [(12, "ACME"), (14, "BETA")])
        self.assertEqual(parsed.skipped, 1)

    def test_criterion_2_a_merged_formula_cell_gives_its_formula_and_saved_value_to_the_second_row(self):
        parsed = read(standard(numbers=numbers(kl=Formula(KL_FORMULA, 49.7))), standard(machine="T2", numbers=numbers(kl=None)),
                      merges={"KHSX 12.26": ["M12:M13"]})
        second = parsed.lines[1]
        self.assertEqual((second.values["kl"], second.texts["kl"], second.kl_formula), (49.7, "49,7", KL_FORMULA))

    def test_criterion_2_a_machine_in_a_range_below_its_top_left_does_not_make_a_line(self):
        parsed = read(standard(), standard(machine=None, customer="BETA"), merges={"KHSX 12.26": ["A12:A13"]})
        self.assertEqual([line.row for line in parsed.lines], [12])
        self.assertEqual(parsed.skipped, 1)

    def test_criterion_2_song_sao_second_row_takes_its_customer_and_a_blank_thickness_from_the_first_row(self):
        second = song_sao(machine="T7", customer=None, numbers=self.PAIR)
        lines = self.song(second, merges=["B12:B13"])
        self.assertEqual((lines[13].customer, lines[13].values["thickness"], lines[13].texts["thickness"]), ("ACME", 70, "70"))
        self.assertEqual(check_line(lines[13]), plan_import.Check("ok", 5))
        self.assertEqual(lines[13].kl_formula, "=G12*I13*0.93*N13*0.000001")
        self.assertEqual((lines[12].values["thickness"], check_line(lines[12]).rule), (70, 5))

    def test_criterion_2_a_dollar_signed_reference_reads_the_same_cell(self):
        lines = self.song(song_sao(machine="T7", numbers=(None, 1000, 1, 1000, 2, Formula("=$G$12*I13*0.93*N13*0.000001", 65.1), 130.2)))
        self.assertEqual((lines[13].values["thickness"], check_line(lines[13]).rule), (70, 5))

    def test_criterion_2_a_reference_to_another_sheet_is_ignored(self):
        lines = self.song(song_sao(machine="T7", numbers=(None, 1000, 1, 1000, 2, Formula("=Other!G12*I13*0.93*N13*0.000001", 65.1), 130.2)),
                          song_sao(machine="T8", numbers=(None, 1000, 1, 1000, 2, Formula("='KHSX 12.26'!G12*I14*0.93*N14*0.000001", 65.1), 130.2)))
        self.assertEqual([(lines[row].values["thickness"], check_line(lines[row]).rule) for row in (13, 14)], [(None, 2)] * 2)

    def test_r3_01_a_qualified_or_quoted_or_ranged_reference_to_the_thickness_lends_nothing(self):
        own = 35  # an own-row thickness of 35 µm against a double-weight 65.1 kg is rule 6; a borrowed 70 would make it rule 5
        for label, formula in (("unquoted unicode sheet", "=Đơ!G12*I13*0.93*N13*0.000001"),
                               ("unquoted unicode sheet ending in ascii", "=Thép!G12*I13*0.93*N13*0.000001"),
                               ("unquoted ascii sheet", "=Other!G12*I13*0.93*N13*0.000001"),
                               ("quoted sheet", "='Thép mỏng'!G12*I13*0.93*N13*0.000001"),
                               ("sheet range", "=SUM(Thép!G12:G13)*I13*0.93*N13*0.000001"),
                               ("quoted string", '=LEN("G12")*I13*0.93*N13*0.000001'),
                               ("range term", "=SUM(G12:G13)*I13*0.93*N13*0.000001"),
                               ("range with a function end", "=SUM(G12:INDEX(G:G,13))*I13*0.93*N13*0.000001"),
                               ("whole column", "=SUM(G:G)*I13*0.93*N13*0.000001"),
                               ("plain next to a range", "=G12*SUM(G12:G13)*I13*0.93*N13*0.000001"),
                               ("plain next to a qualified", "=G12*Thép!G12*I13*0.93*N13*0.000001")):
            with self.subTest(label):
                lines = self.song(song_sao(machine="T7", numbers=(own, 1000, 1, 1000, 2, Formula(formula, 65.1), 130.2)))
                self.assertEqual((lines[13].values["thickness"], check_line(lines[13]).rule), (own, 6))

    def test_r4_01_a_range_with_no_column_bounds_covers_every_column_and_blocks_borrowing(self):
        own = 35
        for label, formula in (("whole row", "=G12*0+65.1+0*SUM(10:10)"),
                               ("whole rows with dollars", "=G12*0+65.1+0*SUM($10:$12)"),
                               ("multi-row", "=G12*0+65.1+0*SUM(10:12)"),
                               ("whole column", "=G12*0+65.1+0*SUM(G:G)"),
                               ("column span", "=G12*0+65.1+0*SUM(A:Z)"),
                               ("bounded control", "=G12*0+65.1+0*SUM(G10:G10)")):
            with self.subTest(label):
                lines = self.song(song_sao(machine="T7", numbers=(own, 1000, 1, 1000, 2, Formula(formula, 65.1), 130.2)))
                self.assertEqual((lines[13].values["thickness"], check_line(lines[13]).rule), (own, 6))

    def test_r4_01_a_range_in_other_columns_still_lets_the_thickness_borrow(self):
        columns = {"thickness": 6, "width": 8, "metres": 13}
        self.assertEqual(plan_import._borrowed("=G12*0+65.1+0*SUM(A:A)", 13, columns), {"thickness": 12})
        self.assertEqual(plan_import._borrowed("=G12*0+65.1+0*SUM(10:10)", 13, columns), {})
        self.assertEqual(plan_import._borrowed("=G12*I13*N13+SUM($10:$12)", 13, columns), {})

    def test_r3_01_a_qualified_width_or_metres_reference_keeps_the_own_row_reading(self):
        blank = song_sao(machine="T7", numbers=(70, None, 1, None, 2, Formula("=G13*Thép!I12*0.93*N12*0.000001", 65.1), 130.2))
        blank[8] = None
        lines = self.song(blank)
        self.assertEqual((lines[13].values["width"], lines[13].values["metres"], check_line(lines[13]).rule), (None, 1000, 2))

    def test_r3_01_an_unreadable_formula_borrows_nothing(self):
        self.assertEqual(plan_import._borrowed("=G12#*I13", 13, {"thickness": 6, "width": 8, "metres": 13}), {})
        self.assertEqual(plan_import._borrowed("=G12*I13", 13, {"thickness": 6, "width": 8, "metres": 13}), {"thickness": 12})

    def test_r3_01_the_real_song_sao_formula_still_borrows_the_row_above(self):
        base = song_sao(machine="T6", numbers=(70, 1000, 1, 1000, 2, Formula("=G16*I17*0.93*N17*0.000001", 65.1), 130.2))
        parsed = parse_workbook(plan_xlsx(standard(), song_sao_lines=[
            song_sao(machine="T5", customer="ACME", numbers=(70, 1000, 1, 1000, 2, Formula("=G12*I12*0.93*N12*0.000001", 65.1), 130.2)),
            song_sao(machine="T6", customer="ACME", numbers=(None, 1000, 1, 1000, 2, Formula("=G12*I13*0.93*N13*0.000001", 65.1), 130.2))]))
        lines = {line.row: line for line in parsed.lines if line.layout == "song_sao"}
        self.assertEqual((lines[13].values["thickness"], check_line(lines[13]).rule), (70, 5))
        self.assertEqual(plan_import._borrowed(base[15].text, 17, {"thickness": 6, "width": 8, "metres": 13}),
                         {"thickness": 16})

    def test_r3_03_merge_ranges_are_read_whatever_the_quote_style_or_prefix(self):
        main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
        rewrites = {
            "single quotes": lambda xml: re.sub(r'<mergeCell ref="([^"]+)"', r"<mergeCell ref='\1'", xml),
            "spaces around the equals sign": lambda xml: re.sub(r'<mergeCell ref="([^"]+)"', r'<mergeCell ref = "\1"', xml),
            "a prefixed element": lambda xml: re.sub(
                r"<mergeCell ", "<x:mergeCell ", xml.replace("<worksheet ", f'<worksheet xmlns:x="{main}" ', 1)),
        }
        for label, change in rewrites.items():
            with self.subTest(label):
                book = rewrite(plan_xlsx(standard(numbers=numbers(kl=Formula(KL_FORMULA, 49.7))),
                                         standard(machine="T2", customer=None, numbers=numbers(kl=None)),
                                         merges={"KHSX 12.26": ["B12:B13", "M12:M13"]}),
                               "xl/worksheets/sheet2.xml", change)
                second = parse_workbook(book).lines[1]
                self.assertEqual((second.customer, second.values["kl"], second.kl_formula), ("ACME", 49.7, KL_FORMULA))
                self.assertEqual(check_line(second), plan_import.Check("ok", 5))

    def test_criterion_2_a_typed_kl_and_an_operand_taken_from_its_own_row_keep_the_current_reading(self):
        lines = self.song(song_sao(machine="T7", numbers=(None, 1000, 1, 1000, 2, 65.1, 130.2)),
                          song_sao(machine="T8", numbers=(30, 1000, 1, 1000, 2, Formula("=G14*I14*0.93*N14*0.000001", 27.9), 55.8)),
                          song_sao(machine="T9", numbers=(30, 1000, 1, 1000, 2, Formula("=G12*G15*I15*0.93*N15*0.000001", 27.9), 55.8)))
        self.assertEqual((lines[13].values["thickness"], check_line(lines[13]).rule), (None, 2))
        self.assertEqual((lines[14].values["thickness"], check_line(lines[14]).rule), (30, 5))
        self.assertEqual(lines[15].values["thickness"], 30)  # G12 and its own G15 both feed the formula: no single other row

    def test_criterion_2_two_other_rows_in_one_column_are_ambiguous_and_change_nothing(self):
        lines = self.song(song_sao(machine="T7", numbers=(None, 1000, 1, 1000, 2, Formula("=(G12+G14)/2*I13*0.93*N13*0.000001", 65.1), 130.2)),
                          song_sao(machine="T8", numbers=(60, 1000, 1, 1000, 2, 55.8, 111.6)))
        self.assertIsNone(lines[13].values["thickness"])

    def test_criterion_2_the_width_and_the_metres_come_from_another_row_the_same_way(self):
        blank = song_sao(machine="T7", numbers=(70, 1000, 1, None, 2, Formula("=G13*I12*0.93*N12*0.000001", 65.1), 130.2))
        blank[8] = None
        lines = self.song(blank)
        self.assertEqual((lines[13].values["width"], lines[13].values["metres"], check_line(lines[13]).rule), (1000, 1000, 5))

    def test_criterion_2_a_referenced_cell_with_no_saved_value_is_rule_2_not_calculated(self):
        lines = self.song(song_sao(machine="T7", numbers=(None, 1000, 1, 1000, 2, Formula("=G14*I13*0.93*N13*0.000001", 65.1), 130.2)),
                          [None] * 6 + [Formula("=70+0")])
        self.assertEqual(check_line(lines[13]), plan_import.Check("ask", 2, plan_import.NOT_CALCULATED))


class PlanTime(unittest.TestCase):
    RECEIVED = datetime(2026, 12, 12, 3, 0, tzinfo=UTC)

    def when(self, saved):
        return plan_time(parse_workbook(plan_xlsx(standard(), saved=saved)), self.RECEIVED)

    def test_the_saved_time_wins_and_is_utc(self):
        self.assertEqual(self.when(SAVED), (SAVED, "saved"))
        self.assertEqual(self.when("2026-12-11T12:49:05+07:00"), (SAVED, "saved"))
        self.assertEqual(self.when("2026-12-11T05:49:05"), (SAVED, "saved"))

    def test_r3_02_the_save_time_is_found_under_any_prefix_bound_to_the_dublin_core_terms_namespace(self):
        core = lambda xml: xml.replace("dcterms:", "d:").replace("xmlns:dcterms", "xmlns:d")
        default = lambda xml: re.sub(r"<dcterms:modified[^>]*>([^<]*)</dcterms:modified>",
                                     r'<modified xmlns="http://purl.org/dc/terms/">\1</modified>', xml)
        for label, change in (("renamed prefix", core), ("default namespace", default)):
            with self.subTest(label):
                book = rewrite(plan_xlsx(standard(), saved=SAVED), "docProps/core.xml", change)
                self.assertEqual(parse_workbook(book).saved, SAVED)

    def test_r3_02_a_modified_element_of_another_namespace_is_not_the_save_time(self):
        book = rewrite(plan_xlsx(standard(), saved=SAVED), "docProps/core.xml",
                       lambda xml: xml.replace("xmlns:dcterms=\"http://purl.org/dc/terms/\"", "xmlns:dcterms=\"urn:other\""))
        self.assertIsNone(plan_import.saved_time(book))

    def test_r3_02_a_broken_core_part_has_no_save_time(self):
        for xml in ("<cp:coreProperties", "", "<root/>"):
            with self.subTest(xml):
                self.assertIsNone(plan_import.saved_time(rewrite(plan_xlsx(standard()), "docProps/core.xml", lambda _: xml)))

    def test_an_absent_or_unparsable_time_uses_the_time_received(self):
        for saved in (None, "garbage", "", "2026-13-45T99:99:99Z"):
            with self.subTest(saved):
                self.assertEqual(self.when(saved), (self.RECEIVED, "received"))

    def test_a_file_name_or_a_cell_never_gives_the_time(self):
        parsed = parse_workbook(plan_xlsx(standard(), saved=None))
        self.assertEqual(plan_time(parsed, self.RECEIVED)[1], "received")  # C7 holds =TODAY()


class Rules(unittest.TestCase):
    """Criterion 3: every rule of R7 at its inclusive bounds."""

    T, W, M = 51, 1000, 1000  # the family: 46.0 (t-1, 0.92) up to 47.43 (t, 0.93)

    def setUp(self):
        self.members = family(self.T, self.W, self.M)
        self.low, self.high = min(self.members), max(self.members)

    def line(self, kl, note=None, **over):
        base = dict(thickness=self.T, width=self.W, metres=self.M, rolls=10, total_metres=9900, total_kl=0, kl=kl)
        return make(note=note, **{**base, **over})

    def rule(self, kl, **kw):
        return check_line(self.line(kl, **kw)).rule

    def test_the_family_has_six_members(self):
        self.assertEqual(len(self.members), 6)
        self.assertAlmostEqual(self.low, 50 * 1000 * 0.92 * 1000e-6)
        self.assertAlmostEqual(self.high, 51 * 1000 * 0.93 * 1000e-6)

    def test_rule_5_ratio_bounds_are_inclusive(self):
        self.assertEqual(self.rule(self.high * 1.03), 5)
        self.assertEqual(self.rule(self.low * 0.97), 5)
        self.assertEqual(self.rule(self.high * 1.0301), 9)
        self.assertEqual(self.rule(self.low * 0.9699), 9)
        self.assertEqual(check_line(self.line(self.low)), plan_import.Check("ok", 5))

    def test_every_density_and_thickness_offset_is_a_member(self):
        for member in self.members:
            self.assertEqual(self.rule(member), 5)

    def test_rule_5_metres_bounds_are_inclusive(self):
        # metres per roll 1000, ten rolls: gap = 1000 - total / 10
        self.assertEqual(self.rule(self.low, total_metres=9750), 5)  # +25
        self.assertEqual(self.rule(self.low, total_metres=10010), 5)  # -1
        self.assertEqual(self.rule(self.low, total_metres=9749), 8)  # +25.1
        self.assertEqual(self.rule(self.low, total_metres=10011), 8)  # -1.1

    def test_rule_8_reads_formula_fits_but_metres_do_not(self):
        check = check_line(self.line(self.low, total_metres=9000))
        self.assertEqual(check, plan_import.Check("ask", 8, "số mét/cuộn không khớp tổng mét"))

    def test_standard_lines_without_rolls_or_total_metres_skip_the_metres_part(self):
        self.assertEqual(self.rule(self.low, rolls=0, total_metres=1), 5)
        self.assertEqual(self.rule(self.low, rolls=10, total_metres=0), 5)
        self.assertEqual(self.rule(self.low, rolls=10, total_metres=0.5), 8)
        self.assertEqual(self.rule(self.low, rolls=None, total_metres=1), 5)

    def test_song_sao_skips_the_metres_part(self):
        line = read(standard(), song_sao_lines=[song_sao()]).lines[1]
        self.assertEqual(check_line(line), plan_import.Check("ok", 5))
        bent = dataclasses.replace(line, values={**line.values, "rolls": 10, "total_metres": 1})
        self.assertEqual(check_line(bent).rule, 5)
        standard_bent = dataclasses.replace(bent, layout="standard")
        self.assertEqual(check_line(standard_bent).rule, 8)

    def test_rule_6_double_bounds_are_inclusive(self):
        self.assertEqual(self.rule(self.high * 2 * 1.05), 6)
        self.assertEqual(self.rule(self.low * 2 * 0.95), 6)
        self.assertEqual(self.rule(self.high * 2 * 1.0501), 9)
        self.assertEqual(self.rule(self.low * 2 * 0.9499), 9)
        self.assertEqual(check_line(self.line(self.low * 2)).reason, "gấp đôi công thức, màng ống hoặc 2 lớp?")

    def test_rule_5_wins_over_6_when_both_would_fit(self):
        wide = dataclasses.replace(LIMITS, thickness_range=(1, 300))
        both = make(thickness=2, width=1000, metres=1000, rolls=0, total_metres=0, kl=2 * 1000 * 0.92 * 1000e-6)
        self.assertEqual(check_line(both, wide).rule, 5)  # t' = t (2) or 2 x (t - 1) (1 x 2): both fit
        only_double = make(thickness=2, width=1000, metres=1000, rolls=0, total_metres=0,
                           kl=2 * 1 * 1000 * 0.92 * 1000e-6 * 1.05)
        self.assertEqual(check_line(only_double, wide).rule, 6)

    def test_rule_7_note_kg_within_a_tenth(self):
        for note, rule in (("13,5 kg/cuộn", 7), ("13,4 kg", 7), ("13,6 kg", 7), ("13.5kg", 7), ("13,3 kg", 9),
                           ("13,7 kg", 9), ("giao 13,5 kg cuộn", 7), ("", 9), (None, 9), ("13,5 cuộn", 9), ("kg 13,5", 9)):
            with self.subTest(note):
                self.assertEqual(check_line(self.line(13.5, note=note)).rule, rule)
        check = check_line(self.line(13.5, note="13,5 kg/cuộn"))
        self.assertEqual(check, plan_import.Check("ask", 7, "theo ghi chú: 13,5 kg/cuộn"))

    def test_a_negative_note_weight_does_not_match_the_printed_one(self):
        self.assertEqual(check_line(self.line(13.5, note="ghi -13,5 kg")).rule, 9)
        for note in ("ghi 13,5 kg", "ghi +13,5kg", "(13,5 kg)"):
            with self.subTest(note):
                self.assertEqual(check_line(self.line(13.5, note=note)).rule, 7)

    def test_only_a_whole_number_token_matches(self):
        for note in ("1.013,5 kg", "12-13,5 kg", "113,5 kg", "−13,5 kg", "mã X13,5 kg", "X13,5kg", "ép_13,5 kg",
                     "đơn Đ13,5 kg"):
            with self.subTest(note):
                self.assertEqual(check_line(self.line(13.5, note=note)).rule, 9)

    def test_rule_9_names_the_printed_and_the_formula_value(self):
        check = check_line(self.line(60.0))
        self.assertEqual(check, plan_import.Check("ask", 9, "in 60 kg, công thức ra 46,0 kg"))
        self.assertEqual(check_line(self.line(60.25)).reason, "in 60,25 kg, công thức ra 46,0 kg")
        self.assertEqual(check_line(self.line(60.123456789)).reason, "in 60,12 kg, công thức ra 46,0 kg")

    def test_rule_4_thickness_and_width_ranges_are_inclusive(self):
        def at(**over):
            ok = {"thickness": 100, "width": 1000}
            ok.update(over)
            return check_line(make(metres=1000, rolls=0, total_metres=0, total_kl=0,
                                   kl=(ok["thickness"] - 1) * ok["width"] * 0.92 * 1000e-6, **ok))

        for over in ({"thickness": 5}, {"thickness": 300}, {"width": 50}, {"width": 3000}):
            with self.subTest(over):
                self.assertEqual(at(**over).rule, 5)
        for over in ({"thickness": 4.99}, {"thickness": 301}, {"width": 49}, {"width": 3001}):
            with self.subTest(over):
                self.assertEqual(at(**over), plan_import.Check("ask", 4, "dày/khổ ngoài khoảng thường"))

    def test_rule_2_when_an_operand_is_null_or_not_positive(self):
        for over in ({"kl": 0}, {"metres": 0}, {"width": 0}, {"thickness": 0}, {"kl": None}, {"metres": None},
                     {"width": -1}, {"thickness": None}):
            with self.subTest(over):
                self.assertEqual(check_line(make(**over)), plan_import.Check("ask", 2, "không đọc đủ cột"))

    def test_rule_2_wins_over_rule_4(self):
        self.assertEqual(check_line(make(thickness=0.5, kl=None)).rule, 2)

    def test_a_line_that_is_rule_2_has_no_formula_value(self):
        self.assertIsNone(plan_import.formula_value(make(width=None)))
        self.assertAlmostEqual(plan_import.formula_value(make()), 44 * 1200 * 0.92 * 1005e-6)

    def test_total_kl_off_is_over_3_percent_of_kl_times_rolls_and_only_information(self):
        def off(total):
            return total_kl_off(make(kl=100, rolls=10, total_kl=total, thickness=100, width=1000, metres=1087))

        self.assertFalse(off(1030))
        self.assertFalse(off(970))
        self.assertTrue(off(1030.01))
        self.assertTrue(off(969.99))
        line = make(kl=49.7, total_kl=9999)
        self.assertTrue(total_kl_off(line))
        self.assertEqual(check_line(line), plan_import.Check("ok", 5))

    def test_total_kl_off_needs_rolls_and_both_weights(self):
        self.assertFalse(total_kl_off(make(rolls=0, total_kl=5)))
        self.assertFalse(total_kl_off(make(kl=None)))
        self.assertFalse(total_kl_off(make(total_kl=None)))

    def test_constants_sit_in_one_named_block(self):
        self.assertEqual((LIMITS.ok_ratio, LIMITS.double_ratio, LIMITS.metres_gap, LIMITS.thickness_range,
                          LIMITS.width_range, LIMITS.total_kl_margin),
                         ((0.97, 1.03), (0.95, 1.05), (-1.0, 25.0), (5, 300), (50, 3000), 0.03))
        self.assertEqual(LIMITS.densities, (0.92, 0.925, 0.93))

    def test_the_real_workbook_family_every_line_of_the_default_plan_is_rule_5(self):
        parsed = read(standard(), standard(machine="T6", numbers=numbers(kl=Formula("=SUM(G)*H*0.92*J*0.000001", 49.7))))
        self.assertEqual([check_line(line).rule for line in parsed.lines], [5, 5])


class Report(unittest.TestCase):
    def test_report_prints_counts_per_sheet_and_rule_and_no_customer_product_code_or_folder(self):
        data = plan_xlsx(standard(customer="SECRETCO", product="SECRETPRODUCT", code="CT777"),
                         standard(numbers=numbers(kl=Formula(KL_FORMULA))), standard(numbers=numbers(kl=60)),
                         ["Tổng", "ghi chú"], song_sao_lines=[song_sao(customer="SECRETCO")])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "KHSX  20.07.xlsx"
            path.write_bytes(data)
            broken = Path(tmp) / "broken.xlsx"
            broken.write_bytes(b"PK\x03\x04 broken")
            nomonth = Path(tmp) / "none.xlsx"
            nomonth.write_bytes(workbook({"Ghi chú": {1: ["x"]}}))
            out = io.StringIO()
            code = plan_import.main(["--report", str(path), str(broken), str(nomonth)], out=out)
        report = out.getvalue()
        self.assertEqual(code, 1)
        self.assertIn("KHSX  20.07.xlsx: 2 sheets read, 4 machine lines, 1 skipped rows", report)
        self.assertIn("plan time 2026-12-11 12:49 (saved)", report)
        self.assertIn("sheet KHSX 12.26 (standard): 3 lines, 1 skipped rows", report)
        self.assertIn("rules 2: 1, 4: 0, 5: 1, 6: 0, 7: 0, 8: 0, 9: 1; Tổng KL lệch 1", report)
        self.assertIn("rule 2 rows 13", report)
        self.assertIn("sheet khsx song sao (song_sao): 1 lines, 0 skipped rows", report)
        self.assertIn("rules 2: 0, 4: 0, 5: 1", report)
        self.assertIn("broken.xlsx: cannot read", report)
        self.assertIn("none.xlsx: Không tìm thấy trang KHSX tháng", report)
        for secret in ("SECRETCO", "SECRETPRODUCT", "CT777", "ACME", "PE trong", tmp):
            self.assertNotIn(secret, report)


if __name__ == "__main__":
    unittest.main()

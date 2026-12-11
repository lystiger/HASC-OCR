"""KHSX import, slice 1 (spec r3 R6, R7; criteria 2 and 3): parse and check, with made-up plans only."""
import dataclasses
import io
import logging
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from hasc import plan_import
from hasc.plan_import import LIMITS, check_line, family, parse_number, parse_pages, parse_pdf, plan_time, total_kl_off
from tests.plan_kit import SONG_SAO_HEADER, STANDARD_HEADER, pdf_pages, song_sao, standard

NUMBER_NAMES = plan_import.NUMBERS
BASE = dict(thickness="45", width="1200", per_core="1", metres="1005", rolls="10", total_metres="10000",
            kl="49,7", total_kl="497")
UTC = timezone.utc


def numbers(**over):
    return tuple({**BASE, **over}[name] for name in NUMBER_NAMES)


def line_of(text):
    return parse_pages([text]).lines[0]


def make(note="", **over):
    return line_of(standard(numbers=numbers(**over), note=note))


def text(value):
    """A float as the plan prints it: comma decimal, every digit kept so a bound stays exact."""
    return repr(value).replace(".", ",")


class Pdf(unittest.TestCase):
    """Criterion 2: through a real, generated PDF read by pypdf in layout mode."""

    def setUp(self):
        self.page1 = ["Ngay cap nhat: 11/12/2026 10:30", STANDARD_HEADER,
                      standard(),
                      standard(customer="Công ty Đông Á", numbers=numbers(thickness="1.200", width="1.200",
                                                                          metres="3686,67", rolls="3.686,67")),
                      standard(machine="T6", customer="BETA", core="giấy", numbers=numbers(kl="13,5", total_kl="135")),
                      "T2   Túi lớn. Số 2 90,0 cm 45 mic x 60,0 cm x 85,0 cm x 15 cm",
                      "T3   Vải lót chưa rõ cột",
                      "Tổng cộng của trang một",
                      "ghi chú không có máy"]
        self.page2 = [standard(numbers=numbers(thickness="40", width="900")),
                      standard(numbers=("13", "14", "15", "1200", "1", "1005", "10", "10000", "49,7", "497")),
                      standard(numbers=("45", "1200", "1", "1005", "10", "10000", "497")),
                      standard(numbers=("45", "1200", "1", "1005", "10", "10000", "49,7", "497", "1", "2", "3"))]
        self.parsed = parse_pdf(pdf_pages([self.page1, self.page2]))

    def lines(self, page):
        return [line for line in self.parsed.lines if line.page == page]

    def test_criterion_2_every_number_of_a_standard_line_is_stored_exactly_with_page_and_position(self):
        first = self.lines(1)[0]
        self.assertEqual((first.page, first.position, first.layout, first.machine), (1, 1, "standard", "T1"))
        self.assertEqual(first.texts, BASE)
        self.assertEqual(first.values, {"thickness": 45, "width": 1200, "per_core": 1, "metres": 1005, "rolls": 10,
                                        "total_metres": 10000, "kl": 49.7, "total_kl": 497})
        self.assertEqual((first.customer, first.customer_key, first.order_date, first.core, first.code),
                         ("ACME", "acme", "14.10", "thêm", "CT101"))
        self.assertEqual(first.product, "PE trong")
        self.assertEqual([(line.page, line.position) for line in self.parsed.lines],
                         [(1, 1), (1, 2), (1, 3), (1, 4), (1, 5), (2, 1), (2, 2), (2, 3), (2, 4)])
        self.assertEqual(self.lines(2)[0].values["thickness"], 40)
        self.assertEqual(self.lines(2)[0].values["width"], 900)

    def test_criterion_2_thousands_and_decimal_marks(self):
        second = self.lines(1)[1]
        self.assertEqual(second.texts["thickness"], "1.200")
        self.assertEqual(second.values["thickness"], 1200)
        self.assertEqual(second.texts["metres"], "3686,67")
        self.assertEqual(second.values["metres"], 3686.67)
        self.assertEqual(second.texts["rolls"], "3.686,67")
        self.assertEqual(second.values["rolls"], 3686.67)
        self.assertEqual(second.customer, "Công ty Đông Á")

    def test_criterion_2_number_marks_table(self):
        for written, expected in (("1.200", 1200), ("11.000", 11000), ("3686,67", 3686.67), ("3.686,67", 3686.67),
                                  ("13,5", 13.5), ("0", 0), ("45", 45), ("1.234.567", 1234567),
                                  ("0.92", None), ("1.2", None), ("12.34", None), ("1,2,3", None),
                                  ("0.925", None), ("1000.000", None), ("1.2000", None), ("", None), ("x", None)):
            with self.subTest(written):
                self.assertEqual(parse_number(written), expected)

    def test_criterion_2_a_bag_line_is_bag_and_a_line_with_no_clear_shape_is_unparsed(self):
        bag, odd = self.lines(1)[3], self.lines(1)[4]
        self.assertEqual((bag.machine, bag.layout, check_line(bag).status), ("T2", "bag", "none"))
        self.assertEqual((odd.machine, odd.layout, check_line(odd).status), ("T3", "unparsed", "none"))
        self.assertEqual(check_line(bag).rule, 1)

    def test_criterion_2_lines_without_a_machine_token_are_counted_as_skipped(self):
        self.assertEqual(self.parsed.skipped, 4)  # the date line, the header, two text lines
        self.assertEqual(self.parsed.pages, 2)
        self.assertEqual(len(self.parsed.lines), 9)

    def test_criterion_2_a_three_thickness_line_stores_the_first_thickness_and_gets_rule_3(self):
        line = self.lines(2)[1]
        self.assertEqual(line.shape, "multi_thickness")
        self.assertEqual(line.values["thickness"], 13)
        self.assertEqual((line.values["width"], line.values["metres"], line.values["kl"]), (1200, 1005, 49.7))
        self.assertIn("13   14   15", line.raw)
        self.assertEqual(check_line(line), plan_import.Check("ask", 3, "dày ghi nhiều số"))

    def test_criterion_2_a_seven_number_line_gets_rule_2_and_no_guessed_value(self):
        line = self.lines(2)[2]
        self.assertEqual(line.shape, "incomplete")
        self.assertEqual((line.texts, line.values), ({}, {}))
        self.assertIn("10000   497", line.raw)
        self.assertEqual(check_line(line), plan_import.Check("ask", 2, "không đọc đủ cột"))
        self.assertEqual((line.customer, line.machine), ("ACME", "T1"))

    def test_criterion_2_eleven_numbers_get_rule_2(self):
        line = self.lines(2)[3]
        self.assertEqual((line.shape, line.values, check_line(line).rule), ("incomplete", {}, 2))

    def test_criterion_2_nine_numbers_that_are_not_thicknesses_get_rule_2(self):
        line = line_of(standard(numbers=("45", "1200", "1", "1005", "10", "10000", "49,7", "497", "12")))
        self.assertEqual((line.shape, check_line(line).rule), ("incomplete", 2))

    def test_criterion_2_two_thicknesses_in_a_ten_number_row_are_not_three(self):
        line = line_of(standard(numbers=("13", "14", "1200", "1", "1005", "10", "10000", "49,7", "497", "5")))
        self.assertEqual(line.shape, "incomplete")  # ten numbers need three thickness-like values

    def test_criterion_2_thickness_values_more_than_20_percent_apart_are_not_thickness_like(self):
        near = line_of(standard(numbers=("40", "48", *numbers()[1:])))
        far = line_of(standard(numbers=("40", "49", *numbers()[1:])))
        self.assertEqual((near.shape, far.shape), ("multi_thickness", "incomplete"))

    def test_criterion_2_the_note_keeps_a_number_before_kg_out_of_the_columns(self):
        line = line_of(standard(numbers=numbers(), note="13,5 kg/cuộn"))
        self.assertEqual((line.shape, line.note), ("complete", "13,5 kg/cuộn"))
        line = line_of(standard(numbers=numbers(), note="13,5kg"))
        self.assertEqual((line.shape, line.note), ("complete", "13,5kg"))

    def test_criterion_2_core_words_in_any_case_and_a_blank_customer(self):
        for core in ("giấy", "nhựa", "thêm", "GIẤY", "Thêm"):
            self.assertEqual(line_of(standard(core=core)).layout, "standard", core)
        blank = line_of("T1   14.10   PE trong   thêm   " + "   ".join(numbers()))
        self.assertEqual((blank.customer, blank.customer_key, blank.order_date), (None, None, "14.10"))

    def test_criterion_2_customer_key_follows_the_alias_map(self):
        aliases = {"vin fast": "VinFast", "vinfast": "VinFast"}
        for written in ("Vin Fast", "VINFAST", "vinfast"):
            parsed = parse_pages([standard(customer=written)], aliases)
            self.assertEqual(parsed.lines[0].customer_key, "vinfast", written)
            self.assertEqual(parsed.lines[0].customer, written)


class SongSao(unittest.TestCase):
    def setUp(self):
        self.pages = [[SONG_SAO_HEADER, song_sao(),
                       song_sao(customer="", received="", numbers=("32", "0", "1000", "0", "5", "1", "1000", "2", "29,4", "58,8")),
                       song_sao(numbers=("30", "0", "1000", "1", "1000", "2", "27,5", "55")),
                       "T1   Song Sao   Túi nhỏ   20 cm"],
                      [standard()]]

    def test_criterion_2_a_song_sao_file_stores_its_numbers_whatever_its_file_name(self):
        data = pdf_pages(self.pages)
        parsed = parse_pdf(data)
        first = parsed.lines[0]
        self.assertEqual((first.layout, first.machine, first.code, first.customer), ("song_sao", "T1", "CT201", "ACME"))
        self.assertEqual(first.texts, {"thickness": "30", "width": "1000", "per_core": "1", "metres": "1000",
                                       "rolls": "2", "kl": "27,5", "total_kl": "55"})
        self.assertEqual(first.values["kl"], 27.5)
        self.assertNotIn("total_metres", first.values)
        for name in ("KHSX SONG SAO 27.10.pdf", "abc.pdf"):
            with self.subTest(name):
                self.assertEqual(parse_pdf(data), parsed)
                self.assertEqual(plan_time(parsed, name, datetime(2026, 12, 11, tzinfo=UTC))[1],
                                 "file_name" if "27.10" in name else "received")

    def test_criterion_2_a_blank_customer_cell_is_null(self):
        parsed = parse_pdf(pdf_pages(self.pages))
        self.assertEqual((parsed.lines[1].customer, parsed.lines[1].customer_key), (None, None))
        self.assertEqual(parsed.lines[1].values["thickness"], 32)

    def test_criterion_2_fewer_trailing_numbers_than_header_columns_is_rule_2(self):
        parsed = parse_pdf(pdf_pages(self.pages))
        short = parsed.lines[2]
        self.assertEqual((short.layout, short.shape, short.values), ("song_sao", "incomplete", {}))
        self.assertEqual(check_line(short).rule, 2)

    def test_criterion_2_a_bag_line_on_a_song_sao_page_is_bag(self):
        parsed = parse_pdf(pdf_pages(self.pages))
        self.assertEqual(parsed.lines[3].layout, "bag")

    def test_criterion_2_a_page_without_the_song_sao_header_is_read_as_standard(self):
        parsed = parse_pdf(pdf_pages(self.pages))
        self.assertEqual((parsed.lines[4].page, parsed.lines[4].layout), (2, "standard"))

    def test_criterion_2_every_set_dao_column_in_the_header_counts(self):
        header = SONG_SAO_HEADER.replace("Set dao", "Set dao 1  Set dao 2")
        row = song_sao(numbers=("30", "0", "1000", "0", "5", "1", "1000", "2", "27,5", "55"))
        self.assertEqual(parse_pages([header + "\n" + row]).lines[0].shape, "incomplete")
        row = song_sao(numbers=("30", "0", "1000", "0", "5", "6", "1", "1000", "2", "27,5", "55"))
        self.assertEqual(parse_pages([header + "\n" + row]).lines[0].shape, "complete")


class PlanTime(unittest.TestCase):
    RECEIVED = datetime(2026, 12, 11, 3, 0, tzinfo=UTC)

    def test_criterion_2_the_page_1_header_time_wins(self):
        parsed = parse_pages(["Ngay cap nhat: 11/12/2026 10:30\nT1 x"])
        when, source = plan_time(parsed, "KHSX 01.01.pdf", self.RECEIVED)
        self.assertEqual((source, when.isoformat()), ("header", "2026-12-11T10:30:00+07:00"))

    def test_criterion_2_the_header_is_read_from_page_1_only(self):
        parsed = parse_pages(["T1 x", "Ngay cap nhat: 11/12/2026 10:30"])
        self.assertEqual(plan_time(parsed, "KHSX 12.11.pdf", self.RECEIVED)[1], "file_name")

    def test_criterion_2_the_file_name_date_counts_from_the_end_of_that_day(self):
        parsed = parse_pages(["T1 x"])
        when, source = plan_time(parsed, "KHSX 12.11.pdf", self.RECEIVED)
        self.assertEqual((source, when.isoformat()), ("file_name", "2026-11-12T23:59:00+07:00"))
        when, _ = plan_time(parsed, "KHSX 12.11.2025.pdf", self.RECEIVED)
        self.assertEqual(when.isoformat(), "2025-11-12T23:59:00+07:00")

    def test_criterion_2_no_date_anywhere_uses_the_time_received(self):
        parsed = parse_pages(["T1 x"])
        for name in ("abc.pdf", "KHSX 31.02.pdf", ""):
            self.assertEqual(plan_time(parsed, name, self.RECEIVED), (self.RECEIVED, "received"), name)


class Rules(unittest.TestCase):
    """Criterion 3: every rule of R7 at its inclusive bounds."""

    T, W, M = 51, 1000, 1000  # the family: 46.0 (t-1, 0.92) up to 47.43 (t, 0.93)

    def setUp(self):
        self.members = family(self.T, self.W, self.M)
        self.low, self.high = min(self.members), max(self.members)

    def line(self, kl, note="", **over):
        base = dict(thickness=str(self.T), width=str(self.W), metres=str(self.M), rolls="10", total_metres="9900",
                    total_kl="0")
        return make(note=note, kl=kl if isinstance(kl, str) else text(kl), **{**base, **over})

    def rule(self, kl, **kw):
        return check_line(self.line(kl, **kw)).rule

    def test_criterion_3_the_family_has_six_members(self):
        self.assertEqual(len(self.members), 6)
        self.assertAlmostEqual(self.low, 50 * 1000 * 0.92 * 1000e-6)
        self.assertAlmostEqual(self.high, 51 * 1000 * 0.93 * 1000e-6)

    def test_criterion_3_rule_5_ratio_bounds_are_inclusive(self):
        self.assertEqual(self.rule(self.high * 1.03), 5)
        self.assertEqual(self.rule(self.low * 0.97), 5)
        self.assertEqual(self.rule(self.high * 1.0301), 9)
        self.assertEqual(self.rule(self.low * 0.9699), 9)
        self.assertEqual(check_line(self.line(self.low)), plan_import.Check("ok", 5))

    def test_criterion_3_every_density_and_thickness_offset_is_a_member(self):
        for member in self.members:
            self.assertEqual(self.rule(member), 5)

    def test_criterion_3_rule_5_metres_bounds_are_inclusive(self):
        # metres per roll 1000, ten rolls: gap = 1000 - total / 10
        self.assertEqual(self.rule(self.low, total_metres="9750"), 5)  # +25
        self.assertEqual(self.rule(self.low, total_metres="10010"), 5)  # -1
        self.assertEqual(self.rule(self.low, total_metres="9749"), 8)  # +25.1
        self.assertEqual(self.rule(self.low, total_metres="10011"), 8)  # -1.1

    def test_criterion_3_rule_8_reads_formula_fits_but_metres_do_not(self):
        check = check_line(self.line(self.low, total_metres="9000"))
        self.assertEqual(check, plan_import.Check("ask", 8, "số mét/cuộn không khớp tổng mét"))

    def test_criterion_3_standard_lines_without_rolls_or_total_metres_skip_the_metres_part(self):
        self.assertEqual(self.rule(self.low, rolls="0", total_metres="1"), 5)
        self.assertEqual(self.rule(self.low, rolls="10", total_metres="0"), 5)
        self.assertEqual(self.rule(self.low, rolls="10", total_metres="0,5"), 8)

    def test_criterion_3_song_sao_skips_the_metres_part(self):
        parsed = parse_pages([SONG_SAO_HEADER + "\n" + song_sao()])
        line = parsed.lines[0]
        self.assertEqual(check_line(line), plan_import.Check("ok", 5))
        bent = dataclasses.replace(line, values={**line.values, "rolls": 10, "total_metres": 1})
        self.assertEqual(check_line(bent).rule, 5)
        standard_bent = dataclasses.replace(bent, layout="standard")
        self.assertEqual(check_line(standard_bent).rule, 8)

    def test_criterion_3_rule_6_double_bounds_are_inclusive(self):
        self.assertEqual(self.rule(self.high * 2 * 1.05), 6)
        self.assertEqual(self.rule(self.low * 2 * 0.95), 6)
        self.assertEqual(self.rule(self.high * 2 * 1.0501), 9)
        self.assertEqual(self.rule(self.low * 2 * 0.9499), 9)
        self.assertEqual(check_line(self.line(self.low * 2)).reason, "gấp đôi công thức, màng ống hoặc 2 lớp?")

    def test_criterion_3_rule_5_wins_over_6_when_both_would_fit(self):
        wide = dataclasses.replace(LIMITS, thickness_range=(1, 300))
        line = make(thickness="2", width="1000", metres="1000", rolls="0", total_metres="0",
                    kl=text(2 * 1000 * 0.92 * 1000e-6))  # t' = t (2) or 2 x (t - 1) (1 x 2): both fit
        self.assertEqual(check_line(line, wide).rule, 5)
        only_double = make(thickness="2", width="1000", metres="1000", rolls="0", total_metres="0",
                           kl=text(2 * 1 * 1000 * 0.92 * 1000e-6 * 1.05))
        self.assertEqual(check_line(only_double, wide).rule, 6)

    def test_criterion_3_rule_7_note_kg_within_a_tenth(self):
        for note, rule in (("13,5 kg/cuộn", 7), ("13,4 kg", 7), ("13,6 kg", 7), ("13.5kg", 7), ("13,3 kg", 9),
                           ("13,7 kg", 9), ("giao 13,5 kg cuộn", 7), ("", 9),
                           ("13,5 cuộn", 2), ("kg 13,5", 2)):  # a note's leading number with no kg is a ninth column
            with self.subTest(note):
                self.assertEqual(check_line(self.line("13,5", note=note)).rule, rule)
        check = check_line(self.line("13,5", note="13,5 kg/cuộn"))
        self.assertEqual(check, plan_import.Check("ask", 7, "theo ghi chú: 13,5 kg/cuộn"))

    def test_criterion_3_rule_9_names_the_printed_and_the_formula_value(self):
        check = check_line(self.line("60,0"))
        self.assertEqual(check, plan_import.Check("ask", 9, "in 60,0 kg, công thức ra 46,0 kg"))

    def test_criterion_3_rule_4_thickness_and_width_ranges_are_inclusive(self):
        def at(**over):
            ok = {"thickness": "100", "width": "1000"}
            ok.update(over)
            t, w = float(ok["thickness"].replace(",", ".")), float(ok["width"].replace(",", "."))
            return check_line(make(metres="1000", rolls="0", total_metres="0", total_kl="0",
                                   kl=text((t - 1) * w * 0.92 * 1000e-6), **ok))

        for over in ({"thickness": "5"}, {"thickness": "300"}, {"width": "50"}, {"width": "3000"}):
            with self.subTest(over):
                self.assertEqual(at(**over).rule, 5)
        for over in ({"thickness": "4,99"}, {"thickness": "301"}, {"width": "49"}, {"width": "3001"}):
            with self.subTest(over):
                self.assertEqual(at(**over), plan_import.Check("ask", 4, "dày/khổ ngoài khoảng thường"))

    def test_criterion_3_rule_2_when_an_operand_is_null_or_not_positive(self):
        for over in ({"kl": "0"}, {"metres": "0"}, {"width": "0"}, {"thickness": "0"}, {"kl": "0.5"}, {"metres": "x1"}):
            with self.subTest(over):
                self.assertEqual(check_line(make(**over)), plan_import.Check("ask", 2, "không đọc đủ cột"))

    def test_criterion_3_rule_3_wins_over_rule_2(self):
        line = line_of(standard(numbers=("13", "14", "15", "1200", "1", "1005", "10", "10000", "0", "497")))
        self.assertEqual((line.shape, line.values["kl"]), ("multi_thickness", 0))
        self.assertEqual(check_line(line).rule, 3)

    def test_criterion_3_rule_1_bag_and_unparsed_are_not_checked(self):
        for layout in ("bag", "unparsed"):
            line = plan_import.Line(1, 1, layout, "T1", "T1 x")
            self.assertEqual(check_line(line), plan_import.Check("none", 1))

    def test_criterion_3_total_kl_off_is_over_3_percent_of_kl_times_rolls_and_only_information(self):
        def off(total):
            return total_kl_off(make(kl="100", rolls="10", total_kl=total, thickness="100", width="1000", metres="1087"))

        self.assertFalse(off("1030"))
        self.assertFalse(off("970"))
        self.assertTrue(off("1030,01"))
        self.assertTrue(off("969,99"))
        line = make(kl="49,7", total_kl="9999")
        self.assertTrue(total_kl_off(line))
        self.assertEqual(check_line(line), plan_import.Check("ok", 5))

    def test_criterion_3_total_kl_off_needs_rolls_and_both_weights(self):
        self.assertFalse(total_kl_off(make(rolls="0", total_kl="5")))
        self.assertFalse(total_kl_off(make(kl="0.5")))
        self.assertFalse(total_kl_off(plan_import.Line(1, 1, "bag", "T2", "T2 Túi")))

    def test_criterion_3_constants_sit_in_one_named_block(self):
        self.assertEqual((LIMITS.ok_ratio, LIMITS.double_ratio, LIMITS.metres_gap, LIMITS.thickness_range,
                          LIMITS.width_range, LIMITS.total_kl_margin),
                         ((0.97, 1.03), (0.95, 1.05), (-1.0, 25.0), (5, 300), (50, 3000), 0.03))
        self.assertEqual(LIMITS.densities, (0.92, 0.925, 0.93))


class Report(unittest.TestCase):
    def setUp(self):
        pypdf_log = logging.getLogger("pypdf")
        level = pypdf_log.level
        pypdf_log.setLevel(logging.CRITICAL)  # the broken file below makes pypdf warn
        self.addCleanup(pypdf_log.setLevel, level)

    def test_report_prints_counts_pages_and_no_customer_product_or_code(self):
        pages = [["Ngay cap nhat: 11/12/2026 10:30", standard(customer="SECRETCO", product="SECRETPRODUCT CT777"),
                  standard(numbers=("45", "1200", "1", "1005", "10", "10000", "497")),
                  "T2   Túi lớn 90 cm"],
                 [standard(numbers=("13", "14", "15", "1200", "1", "1005", "10", "10000", "49,7", "497")),
                  standard(numbers=("45", "1200", "1", "1005", "10", "10000", "497"))]]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "KHSX 12.11.pdf"
            path.write_bytes(pdf_pages(pages))
            broken = Path(tmp) / "broken.pdf"
            broken.write_bytes(b"%PDF-1.4 not a pdf")
            out = io.StringIO()
            code = plan_import.main(["--report", str(path), str(broken)], out=out)
        report = out.getvalue()
        self.assertEqual(code, 1)
        self.assertIn("KHSX 12.11.pdf: 2 pages, 5 machine lines, 1 skipped lines", report)
        self.assertIn("plan time 2026-12-11 10:30 (header)", report)
        self.assertIn("layouts standard 4, song_sao 0, bag 1, unparsed 0", report)
        self.assertIn("rules 1: 1, 2: 2, 3: 1, 4: 0, 5: 1", report)
        self.assertIn("rule 2 pages (page:lines) 1, 2", report)
        self.assertIn("rule 3 pages (page:lines) 2", report)
        self.assertIn("broken.pdf: cannot read", report)
        for secret in ("SECRETCO", "SECRETPRODUCT", "CT777", "ACME"):
            self.assertNotIn(secret, report)
        self.assertNotIn(tmp, report)


if __name__ == "__main__":
    unittest.main()

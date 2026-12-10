import unittest

from hasc.reader import reading


def cells(**values):
    return {"cells": {k: {"value": v, "doubt": False} for k, v in values.items()}}


def result(*rows, layout="form_a"):
    return {"layout": layout, "page": {}, "rows": list(rows), "reader_name": "primary"}


def thick(average, **values):
    """A row whose six thicknesses are 60: it passes the average rule at 60 and fails it at anything else."""
    return cells(**{f"thickness_{i}": 60 for i in range(1, 7)}, thickness_avg=average, **values)


class StubReader:
    def __init__(self, *results):
        self.results, self.efforts = list(results), []

    def read(self, image, effort="low"):
        self.efforts.append(effort)
        return self.results.pop(0)


class Reading(unittest.TestCase):
    def test_clean_page_reads_once(self):
        stub = StubReader(result(cells(gross_kg=17.6, core_kg=0.8, net_kg=16.8)))
        out = reading.read_sheet(stub, b"jpg")
        self.assertEqual(stub.efforts, ["low"])
        self.assertEqual(out["rows"][0]["flags"], [])

    def test_rule_failure_rereads_and_takes_the_passing_row(self):
        stub = StubReader(result(thick(61)), result(thick(60)))
        out = reading.read_sheet(stub, b"jpg")
        self.assertEqual(stub.efforts, ["low", "high"])
        self.assertEqual(out["rows"][0]["cells"]["thickness_avg"]["value"], 60)
        self.assertEqual(out["rows"][0]["flags"], [])
        self.assertEqual(out["rereads"], 1)

    def test_still_failing_keeps_first_reading_and_flags(self):
        stub = StubReader(result(thick(61)), result(thick(62)))
        out = reading.read_sheet(stub, b"jpg")
        self.assertEqual(out["rows"][0]["cells"]["thickness_avg"]["value"], 61)
        self.assertEqual(out["rows"][0]["flags"], ["thickness"])

    def test_criterion_13_a_net_weight_mismatch_neither_flags_nor_rereads(self):
        stub = StubReader(result(cells(gross_kg=17.6, core_kg=0.8, net_kg=16.6)))
        out = reading.read_sheet(stub, b"jpg")
        self.assertEqual((stub.efforts, out["rows"][0]["flags"], out["rereads"]), (["low"], [], 0))

    def test_reread_with_different_row_count_is_ignored(self):
        stub = StubReader(result(thick(61)), result(cells(net_kg=1), cells(net_kg=2)))
        out = reading.read_sheet(stub, b"jpg")
        self.assertEqual(len(out["rows"]), 1)
        self.assertEqual(out["rows"][0]["flags"], ["thickness"])

    def test_doubtful_cell_is_flagged(self):
        row = cells(net_kg=16.8)
        row["cells"]["net_kg"]["doubt"] = True
        out = reading.read_sheet(StubReader(result(row)), b"jpg")
        self.assertEqual(out["rows"][0]["flags"], ["doubt:net_kg"])


if __name__ == "__main__":
    unittest.main()

import unittest

from hasc.rules import rules


def cells(**values):
    return {"cells": {k: {"value": v, "doubt": False} for k, v in values.items()}}


class NoWeightRule(unittest.TestCase):
    def test_criterion_13_the_net_arithmetic_rule_is_gone(self):
        self.assertFalse(hasattr(rules, "weight_rule"))
        for net in (16.8, 16.6, 1.0):  # exact, a little off, far off: never a flag
            self.assertEqual(rules.failures(cells(gross_kg=17.6, core_kg=0.8, net_kg=net)), [])
            self.assertEqual(rules.failures(cells(gross_kg=17.6, core_kg=0.8, net_kg=net), layout="back"), [])


class ThicknessRule(unittest.TestCase):
    def test_average(self):
        row = cells(**{f"thickness_{i}": 60 for i in range(1, 7)}, thickness_avg=60)
        self.assertTrue(rules.thickness_rule(row))
        row["cells"]["thickness_avg"]["value"] = 61
        self.assertFalse(rules.thickness_rule(row))

    def test_skips_when_a_value_is_empty(self):
        self.assertIsNone(rules.thickness_rule(cells(thickness_1=60, thickness_avg=60)))


class Failures(unittest.TestCase):
    def test_clean_row_has_no_failures(self):
        self.assertEqual(rules.failures(cells(gross_kg=17.6, core_kg=0.8, net_kg=16.8)), [])

    def test_thickness_failure(self):
        row = cells(**{f"thickness_{i}": 60 for i in range(1, 7)}, thickness_avg=61)
        self.assertEqual(rules.failures(row), ["thickness"])

    def test_criterion_13_the_thickness_average_rule_still_flags_beside_a_net_mismatch(self):
        row = cells(**{f"thickness_{i}": 60 for i in range(1, 7)}, thickness_avg=61,
                    gross_kg=17.6, core_kg=0.8, net_kg=16.6)
        self.assertEqual(rules.failures(row), ["thickness"])

    def test_flag_row_combines_failures_and_doubt(self):
        row = cells(**{f"thickness_{i}": 60 for i in range(1, 7)}, thickness_avg=61, net_kg=16.6)
        row["cells"]["net_kg"]["doubt"] = True
        self.assertEqual(rules.flag_row(row), ["thickness", "doubt:net_kg"])


if __name__ == "__main__":
    unittest.main()

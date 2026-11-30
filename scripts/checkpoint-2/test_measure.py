"""Regression checks of the DDL validator called by the measurement collector."""

from pathlib import Path
import unittest

from measure import validate_definitions


ARTIFACTS = Path(__file__).resolve().parents[2] / "artifacts/checkpoint-2/metrics/initial"


class DefinitionTests(unittest.TestCase):
    def setUp(self):
        self.definitions = {variant: (ARTIFACTS / f"{variant}.sql").read_text() for variant in ("A", "C")}

    def set_granularity(self, variant, value):
        expected = 8192 if variant == "A" else 2048
        old = f"index_granularity = {expected}"
        self.assertIn(old, self.definitions[variant])
        self.definitions[variant] = self.definitions[variant].replace(old, f"index_granularity = {value}")

    def test_expected_8192_2048_pair_passes(self):
        validate_definitions(self.definitions)

    def test_identical_4096_4096_pair_is_rejected(self):
        self.set_granularity("A", 4096)
        self.set_granularity("C", 4096)
        with self.assertRaisesRegex(ValueError, r"Variant A .*expected index_granularity=8192, got 4096"):
            validate_definitions(self.definitions)

    def test_swapped_2048_8192_pair_is_rejected(self):
        self.set_granularity("A", 2048)
        self.set_granularity("C", 8192)
        with self.assertRaisesRegex(ValueError, r"Variant A .*expected index_granularity=8192, got 2048"):
            validate_definitions(self.definitions)

    def test_wrong_c_granularity_reports_c(self):
        self.set_granularity("C", 4096)
        with self.assertRaisesRegex(ValueError, r"Variant C .*expected index_granularity=2048, got 4096"):
            validate_definitions(self.definitions)

    def test_granularity_bytes_cannot_replace_missing_row_granularity(self):
        self.definitions["A"] = self.definitions["A"].replace("index_granularity = 8192, ", "")
        self.definitions["A"] = self.definitions["A"].replace(
            "index_granularity_bytes = 0", "index_granularity_bytes = 8192")
        with self.assertRaisesRegex(ValueError, r"Variant A .*expected index_granularity=8192, got missing"):
            validate_definitions(self.definitions)

    def test_other_parameter_difference_is_still_rejected(self):
        self.definitions["C"] = self.definitions["C"].replace("fsync_after_insert = 1", "fsync_after_insert = 0")
        with self.assertRaisesRegex(ValueError, "differ in more than the intended row granularity"):
            validate_definitions(self.definitions)

    def test_equal_nonzero_byte_limits_are_still_rejected(self):
        for variant in ("A", "C"):
            self.definitions[variant] = self.definitions[variant].replace(
                "index_granularity_bytes = 0", "index_granularity_bytes = 4096")
        with self.assertRaisesRegex(ValueError, "differ in more than the intended row granularity"):
            validate_definitions(self.definitions)


if __name__ == "__main__":
    unittest.main()

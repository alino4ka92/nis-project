"""Checks of the paired experiment's validity and timing decision rule."""

import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from summarize import query_id, schedule, summarize, write_json


class PairedSummaryTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.run = {"run_id": "test", "status": "complete", "measured_rounds": 6,
                    "warmup_rounds": 1, "expected_answer": {"matched_rows": 1004, "width_sum": 1522846}}
        self.answers, self.logs, self.measurements = [], [], []
        for item in schedule(6, 1):
            qid = query_id("test", item)
            self.answers.append({**item, "query_id": qid, "answer": self.run["expected_answer"].copy()})
            values = {"elapsed_ms": 4 if item["variant"] == "A" else 1,
                      "read_rows": 16384 if item["variant"] == "A" else 4096,
                      "read_bytes": 98304 if item["variant"] == "A" else 24576,
                      "user_cpu_time_us": 900, "system_cpu_time_us": 100,
                      "cpu_time_us": 1000, "memory_usage_bytes": 400000, "has_cpu_events": 1}
            self.logs.append({"query_id": qid, "type": "QueryFinish", "exception_code": 0,
                              "is_initial_query": 1, **values})
            if item["phase"] == "measure":
                self.measurements.append({**item, "query_id": qid, **values})
        self.parts = [{"table": "A", "name": "all_1_1_0"}, {"table": "C", "name": "all_1_1_0"}]

    def save(self):
        write_json(self.directory / "run.json", self.run)
        for name, records in (("answers", self.answers), ("query-log", self.logs), ("measurements", self.measurements)):
            (self.directory / f"{name}.jsonl").write_text("".join(json.dumps(row) + "\n" for row in records))
        for name in ("parts-before", "parts-after"):
            write_json(self.directory / f"{name}.json", self.parts)

    def set_duration(self, variant, number, value):
        qid = f"test-Q01-{variant}-measure{number}"
        for row in (*self.measurements, *self.logs):
            if row["query_id"] == qid:
                row["elapsed_ms"] = value

    def test_variants_are_separate_and_warmups_are_excluded(self):
        self.logs[0]["elapsed_ms"] = 10000
        self.save()
        rows, pairs, comparison = summarize(self.directory)
        self.assertEqual([r["elapsed_ms_median"] for r in rows], [4, 1])
        self.assertEqual([p["order"] for p in pairs], ["AC", "CA"] * 3)
        self.assertEqual(comparison["read_rows_reduction"], 0.75)
        self.assertFalse(comparison["needs_followup"])

    def test_missing_duplicate_foreign_and_warmup_measurements_rejected(self):
        original = copy.deepcopy(self.measurements)
        for mode in ("missing", "duplicate", "foreign", "warmup"):
            with self.subTest(mode=mode):
                self.measurements = copy.deepcopy(original)
                if mode == "missing": self.measurements.pop()
                elif mode == "duplicate": self.measurements.append(self.measurements[0].copy())
                else: self.measurements[0]["query_id"] = "another-run" if mode == "foreign" else "test-Q01-A-warmup1"
                self.save()
                with self.assertRaises(ValueError): summarize(self.directory)

    def test_wrong_answers_and_execution_order_rejected(self):
        original = copy.deepcopy(self.answers)
        for mode in ("answer", "order"):
            with self.subTest(mode=mode):
                self.answers = copy.deepcopy(original)
                if mode == "answer": self.answers[0]["answer"]["matched_rows"] = 0
                else: self.answers[2], self.answers[3] = self.answers[3], self.answers[2]
                self.save()
                with self.assertRaises(ValueError): summarize(self.directory)

    def test_failed_log_or_changed_parts_rejected(self):
        self.save()
        write_json(self.directory / "parts-after.json", [])
        with self.assertRaises(ValueError): summarize(self.directory)
        self.logs[0]["type"] = "ExceptionWhileProcessing"
        self.save()
        with self.assertRaises(ValueError): summarize(self.directory)
        self.run["status"] = "failed"
        self.save()
        with self.assertRaises(ValueError): summarize(self.directory)

    def test_cpu_and_raw_log_consistency_checked(self):
        original = copy.deepcopy(self.measurements)
        for key, value in (("has_cpu_events", 0), ("cpu_time_us", 999), ("read_bytes", -1),
                           ("read_bytes", "98304"), ("read_bytes", True), ("read_bytes", 1)):
            with self.subTest(key=key, value=value):
                self.measurements = copy.deepcopy(original)
                self.measurements[0][key] = value
                self.save()
                with self.assertRaises(ValueError): summarize(self.directory)

    def test_timer_resolution_direction_changes_and_outliers_require_followup(self):
        for number in range(1, 7):
            self.set_duration("A", number, 1)
            self.set_duration("C", number, 0)
        self.save()
        self.assertTrue(summarize(self.directory)[2]["needs_followup"])
        self.set_duration("A", 1, 0)
        self.set_duration("C", 1, 2)
        self.save()
        self.assertTrue(summarize(self.directory)[2]["needs_followup"])
        self.set_duration("A", 2, 24)
        self.save()
        rows, _, comparison = summarize(self.directory)
        self.assertEqual(rows[0]["elapsed_ms_max"], 24)
        self.assertIsNone(comparison["time_ratio_A_over_C"])
        self.assertTrue(comparison["needs_followup"])


if __name__ == "__main__":
    unittest.main()

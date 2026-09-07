import csv
import tempfile
import unittest
from pathlib import Path

from audit_archive import CONTEXT, FIELDS, audit, signature, write_report


class ArchiveAuditTests(unittest.TestCase):
    def make_csv(self, directory, name, rows):
        path = Path(directory) / name
        fields = list(dict.fromkeys(CONTEXT + FIELDS))
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            for row in rows:
                writer.writerow(dict(sheet_name="1 курс", date="2026-05-21",
                                     lesson_number="1", group="А", **row))
        return path

    def test_comparison_preserves_zero_duplicates_and_ignores_order(self):
        a = dict(subject="Алгебра", teacher=None, classroom=None, subgroup=0, part=0)
        b = dict(a, subgroup=1)
        csv_a = {k: "" if v is None else str(v) for k, v in a.items()}
        self.assertEqual(signature([a]), signature([csv_a]))
        self.assertEqual(signature([a, b]), signature([b, a]))
        self.assertNotEqual(signature([a]), signature([a, a]))
        self.assertNotEqual(signature([a]), signature([dict(a, subgroup=None)]))

    def test_parts_multiline_source_and_conflicting_snapshots(self):
        raw = "Алгебра (1ч) /\nФизика (1ч)"
        a = dict(raw_cell=raw, subject="Алгебра", teacher="", classroom="", subgroup=0, part=1)
        b = dict(a, subject="Физика", part=2)
        with tempfile.TemporaryDirectory() as directory:
            first = self.make_csv(directory, "a.csv", [a, b])
            second = self.make_csv(directory, "b.csv", [dict(a, classroom="100"), b])
            summary, cases, conflicts = audit([second, first], lambda _: [b, a])
            self.assertEqual(summary["cells"], 2)
            self.assertEqual(summary["matches"], 1)
            self.assertEqual(summary["field_differences"]["classroom"], 1)
            self.assertEqual(len(conflicts), 1)
            self.assertEqual(cases[0]["source"]["record_numbers"], [1, 2])
            output = Path(directory) / "report"
            write_report(output, summary, cases, conflicts)
            self.assertTrue((output / "cases.jsonl").is_file())
            with self.assertRaises(FileExistsError):
                write_report(output, summary, cases, conflicts)

    def test_parser_exception_is_a_mismatch_with_source(self):
        def broken(raw):
            raise ValueError("bad input")
        with tempfile.TemporaryDirectory() as directory:
            path = self.make_csv(directory, "a.csv", [dict(raw_cell="x")])
            summary, cases, _ = audit([path], broken)
            self.assertEqual(summary["parser_errors"], 1)
            self.assertFalse(cases[0]["matches"])
            self.assertIn("ValueError", cases[0]["parser_error"])

    def test_missing_columns_fail_explicitly(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "a.csv"
            path.write_text("raw_cell\nx\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "missing columns"):
                audit([path], lambda _: [])


if __name__ == "__main__":
    unittest.main()

import csv
import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import parsers
from audit_archive import signature
from check_for_duplicates import check_for_duplicates
from sheet import Sheet


class LessonStructureTests(unittest.TestCase):
    def setUp(self):
        # Structural tests must not depend on local, git-ignored YAML files.
        for name, value in {
            "SUBJECTS_SWAPS": {"Инострaнный язык": "Иностранный язык"},
            "TEACHER_SWAPS": {},
            "TEACHER_EXCLUDE": {"история р", "тестирование ис", "основы ос"},
            "CLASSROOM_EXCLUDE": {"ср", "самостоятельная", "консультация"},
        }.items():
            manager = patch.object(parsers, name, value)
            manager.start()
            self.addCleanup(manager.stop)

    def test_archive_fixtures(self):
        path = Path(__file__).parent / "fixtures" / "lesson_cells.json"
        for case in json.loads(path.read_text(encoding="utf-8")):
            with self.subTest(case=case["id"]):
                self.assertEqual(signature(parsers.parse_lesson_cell(case["raw_cell"])),
                                 signature(case["expected"]))
                self.assertEqual(sorted(a['kind'] for r in parsers.parse_lesson_cell(case['raw_cell'])
                                        for a in r['annotations']), case['expected_annotation_kinds'])

    def test_subgroups_without_spaces_and_explicit_reversed_order(self):
        rows = parsers.parse_lesson_cell(
            "Физика Иванов И.И. (2005) ( 2 П )/Петров П.П. (1п) (2305)")
        self.assertEqual([(r["teacher"], r["classroom"], r["subgroup"], r["part"]) for r in rows],
                         [("Иванов И.И.", "2005", 2, 0), ("Петров П.П.", "2305", 1, 0)])

    def test_explicit_second_subject_and_teacher_only_continuation(self):
        rows = parsers.parse_lesson_cell(
            "Физика Иванов И.И. (2005) / История Петров П.П. (2305) / Сидоров С.С. (2306)")
        self.assertEqual([r["subject"] for r in rows], ["Физика", "История", "История"])
        self.assertEqual([r["subgroup"] for r in rows], [0, 1, 2])
        self.assertEqual([r["part"] for r in rows], [1, 2, 2])

    def test_one_hour_consultations_are_sequential_parts(self):
        rows = parsers.parse_lesson_cell(
            "Диплом (Консультация 1ч.) Иванов И.И. / Диплом (Консультация 1ч.) Петров П.П.")
        self.assertEqual([r["part"] for r in rows], [1, 2])
        self.assertEqual([r["subgroup"] for r in rows], [0, 0])
        self.assertEqual(rows[0]["subject"], "Диплом")
        self.assertEqual(rows[0]['annotations'][0]['duration_hours'], 1)
        self.assertNotIn('annotation_duration_needs_review', rows[0]['diagnostics'])

    def test_subject_punctuation_is_preserved(self):
        row = parsers.parse_lesson_cell("Основы управления проектами. Иванов И.И. (100)")[0]
        self.assertEqual(row["subject"], "Основы управления проектами.")

    def test_hour_markers_at_end_and_self_study(self):
        rows = parsers.parse_lesson_cell(
            "Физика (Самостоятельная работа 1 ч.) Иванов И.И. / История Петров П.П. (1ч)")
        self.assertEqual([r["subject"] for r in rows], ["Физика", "История"])
        self.assertEqual(rows[0]['annotations'][0]['kind'], 'self_study')
        self.assertEqual([r["part"] for r in rows], [1, 2])
        self.assertTrue(all(r["classroom"] is None for r in rows))

    def test_empty_cells(self):
        for value in (None, "", "-", " "):
            self.assertEqual(parsers.parse_lesson_cell(value), [])

    def test_sheet_csv_roundtrip_and_duplicate_detection(self):
        raw = "Физика (1ч) Иванов И.И. (100) / История (1ч) Петров П.П. (200)"
        lessons = Sheet("1 курс", [[], ["", "", "А"], ["21.05", "1", raw]]).lessons
        self.assertEqual([r["part"] for r in lessons], [1, 2])
        self.assertEqual([r["subgroup"] for r in lessons], [0, 0])
        self.assertTrue(all(r["raw_cell"] == raw for r in lessons))
        stream = io.StringIO()
        writer = csv.DictWriter(stream, fieldnames=list(lessons[0]))
        writer.writeheader()
        writer.writerows(lessons)
        stream.seek(0)
        self.assertEqual([r["part"] for r in csv.DictReader(stream)], ["1", "2"])
        log = io.StringIO()
        with redirect_stdout(log):
            check_for_duplicates(lessons)
        self.assertNotIn("ДУБЛИКАТ УРОКА:", log.getvalue())
        log = io.StringIO()
        with redirect_stdout(log):
            check_for_duplicates(lessons + [lessons[0]])
        self.assertIn("ДУБЛИКАТ УРОКА:", log.getvalue())


if __name__ == "__main__":
    unittest.main()

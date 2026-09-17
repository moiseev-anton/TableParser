import json
import unittest
from pathlib import Path
from unittest.mock import patch

from audit_archive import signature
from parsers import parse_lesson_cell


class ReportedCasesTests(unittest.TestCase):
    def test_user_reported_cases(self):
        cases = json.loads((Path(__file__).parent / 'fixtures/reported_lesson_cases.json').read_text(encoding='utf-8'))
        subjects = [row['subject'] for case in cases for row in case['expected']]
        rooms = [row['classroom'] for case in cases for row in case['expected'] if row['classroom']]
        with patch('parsers.TEACHER_SWAPS', {}), patch('parsers.SUBJECTS_SWAPS', {
                'Мaтематика': 'Математика', 'Инострaнный язык': 'Иностранный язык'}):
            for case in cases:
                with self.subTest(case=case['id']):
                    actual = parse_lesson_cell(case['raw_cell'], known_subjects=subjects, known_classrooms=rooms)
                    self.assertEqual(signature(actual), signature(case['expected']))
                    self.assertEqual([[a['kind'] for a in row['annotations']] for row in actual], case['annotation_kinds'])
                    if case.get('requires_review'):
                        self.assertIn(case['requires_review'], actual[0]['diagnostics'])

    def test_abbreviation_is_not_a_teacher_and_lowercase_name_is(self):
        self.assertIsNone(parse_lesson_cell('Тестирование ИС')[0]['teacher'])
        self.assertEqual(parse_lesson_cell('Математика иванов И.И. (1207)')[0]['teacher'], 'Иванов И.И.')

    def test_no_forward_inheritance_when_following_subjects_disagree(self):
        rows = parse_lesson_cell('Иванов И.И. / Физика Петров П.П. / История Сидоров С.С.')
        self.assertIsNone(rows[0]['subject'])

    def test_joined_subject_and_capitalized_teacher_from_archive(self):
        rows = parse_lesson_cell('УП.02 Учебная практикаТимофеев М.Н. (1п) / Анисимов И.В. (2п)')
        self.assertEqual([r['subject'] for r in rows], ['УП.02 Учебная практика'] * 2)
        self.assertEqual([r['teacher'] for r in rows], ['Тимофеев М.Н.', 'Анисимов И.В.'])
        self.assertEqual([r['subgroup'] for r in rows], [1, 2])

    def test_first_unmarked_part_precedes_later_hour(self):
        rows = parse_lesson_cell('Физика Иванов И.И. / История (1ч) Петров П.П.')
        self.assertEqual([r['part'] for r in rows], [1, 2])
        self.assertEqual([r['subgroup'] for r in rows], [0, 0])

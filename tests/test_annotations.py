import csv
import io
import json
import unittest
from unittest.mock import patch

from audit_archive import semantic_signature
from lesson_annotations import extract_annotations
from parsers import parse_lesson_cell
from schedule_csv import FIELDNAMES, write_schedule
from sheet import Sheet


class AnnotationTests(unittest.TestCase):
    def parse(self, raw, **context):
        with patch('parsers.SUBJECTS_SWAPS', {}), patch('parsers.TEACHER_SWAPS', {}):
            return parse_lesson_cell(raw, **context)

    def test_longest_phrase_and_observed_typos(self):
        cases = {
            'Консультация перед экзаменом': 'consultation',
            'Консуьтация перед экзаменом': 'consultation',
            'Консультация перед эзаменом': 'consultation',
            'Консультация перед Экзамен': 'consultation',
            'Самостоятеьная работа': 'self_study',
            'Самостоятельня работа': 'self_study',
            'Консльтация': 'consultation',
            'Комплексный экзамен': 'comprehensive_exam',
            'Дифференцированный зачет': 'graded_credit',
            'Зачёт': 'credit',
        }
        for text, kind in cases.items():
            with self.subTest(text=text):
                row, = self.parse(f'Физика ({text}) Иванов И.И. (100)')
                self.assertEqual(row['subject'], 'Физика')
                self.assertEqual(row['teacher'], 'Иванов И.И.')
                self.assertEqual(row['annotations'], [{'kind': kind, 'text': row['annotations'][0]['text'], 'raw': f'({text})'}])

    def test_self_study_hour_is_both_annotation_and_part(self):
        row, = self.parse('Физика (Самостоятельная работа 1ч) Иванов И.И. (100)')
        self.assertEqual((row['subject'], row['part'], row['subgroup']), ('Физика', 1, 0))
        self.assertEqual(row['annotations'], [{'kind': 'self_study', 'text': 'Самостоятельная работа',
                                               'raw': '(Самостоятельная работа 1ч)', 'duration_hours': 1}])

    def test_consultation_variants_have_one_type_and_title(self):
        for spelling in ('Консультация', 'Консультация перед экзаменом'):
            row, = self.parse(f'Физика ({spelling}) Иванов И.И. (100)')
            self.assertEqual(row['annotations'], [{'kind': 'consultation', 'text': 'Консультация',
                                                   'raw': f'({spelling})'}])
        legacy = dict(subject='Физика', annotations=[{'kind': 'pre_exam_consultation'}])
        current = dict(subject='Физика', annotations=[{'kind': 'consultation'}])
        self.assertEqual(semantic_signature([legacy]), semantic_signature([current]))

    def test_broken_annotation_brackets_do_not_split_teacher(self):
        for note in ('(Экзамен', 'Экзамен)', 'Экзамен'):
            with self.subTest(note=note):
                row, = self.parse(f'Физика {note} Иванов И.И. (100)', known_subjects=['Физика'])
                self.assertEqual((row['subject'], row['teacher'], row['classroom']), ('Физика', 'Иванов И.И.', '100'))
                self.assertEqual(row['annotations'][0]['kind'], 'exam')
                self.assertIn('annotation_brackets_recovered', row['diagnostics'])

    def test_bare_annotation_requires_subject_evidence(self):
        row, = self.parse('Физика Экзамен Иванов И.И. (100)')
        self.assertEqual(row['subject'], 'Физика Экзамен')
        self.assertEqual(row['annotations'], [])
        self.assertIn('ambiguous_annotation', row['diagnostics'])

    def test_classroom_brackets_require_catalog_and_teacher_anchor(self):
        for room in ('(100', '100)', '100', 'ауд. 100'):
            with self.subTest(room=room):
                row, = self.parse(f'Физика Иванов И.И. {room}', known_classrooms=['100'])
                self.assertEqual((row['subject'], row['teacher'], row['classroom']), ('Физика', 'Иванов И.И.', '100'))
                self.assertIn('classroom_brackets_recovered', row['diagnostics'])
        row, = self.parse('Физика Иванов И.И. 101', known_classrooms=['100'])
        self.assertIsNone(row['classroom'])
        self.assertIn('101', row['subject'])
        row, = self.parse('МДК 100', known_classrooms=['100'])
        self.assertIsNone(row['classroom'])

    def test_inheritance_stops_at_new_subject(self):
        rows = self.parse('Физика (Экзамен) Иванов И.И. / Петров П.П. / История Сидоров С.С.')
        self.assertEqual([r['subject'] for r in rows], ['Физика', 'Физика', 'История'])
        self.assertEqual([[a['kind'] for a in r['annotations']] for r in rows], [['exam'], ['exam'], []])

    def test_unknown_longer_note_and_subject_parentheses_are_preserved(self):
        for subject in ('Физика (подготовка Экзамен)', 'Экономика (по отраслям)', 'Подготовка к экзамену'):
            with self.subTest(subject=subject):
                row, = self.parse(subject + ' Иванов И.И. (100)')
                self.assertEqual(row['subject'], subject)
                self.assertEqual(row['annotations'], [])

    def test_multiple_notes_and_end_position(self):
        row, = self.parse('Физика (Консультация) Иванов И.И. (100) (Экзамен)')
        self.assertEqual(row['classroom'], '100')
        self.assertEqual([a['kind'] for a in row['annotations']], ['consultation', 'exam'])

    def test_csv_json_roundtrip_and_annotation_column_positions(self):
        raw = 'Физика (СР 1ч) Иванов И.И. (100)'
        lessons = Sheet('1 курс', [[], ['', '', 'А'], ['21.05', '1', raw]]).lessons
        stream = io.StringIO()
        write_schedule(stream, lessons, technical=True)
        stream.seek(0)
        row, = list(csv.DictReader(stream))
        self.assertEqual(FIELDNAMES[3:6], ['subject', 'annotation', 'teacher'])
        self.assertEqual(FIELDNAMES[11:14], ['notes', 'teacher_known', 'classroom_known'])
        self.assertEqual(json.loads(row['annotations']), lessons[0]['annotations'])
        self.assertEqual(json.loads(row['diagnostics']), lessons[0]['diagnostics'])
        self.assertEqual(row['raw_cell'], raw)
        self.assertNotIn('Самостоятельная', row['notes'])

    def test_migration_comparison_keeps_missing_notes_visible(self):
        base = dict(subject='Физика', teacher='Иванов И.И.', classroom='100', part=0, subgroup=0)
        old = dict(base, subject='Физика (СР)')
        new = dict(base, annotations=[dict(kind='self_study', text='Самостоятельная работа', raw='(СР)')])
        self.assertEqual(semantic_signature([old]), semantic_signature([new]))
        self.assertNotEqual(semantic_signature([base]), semantic_signature([new]))
        self.assertNotEqual(semantic_signature([old]), semantic_signature([dict(new, classroom='200')]))

    def test_annotation_and_classroom_in_different_positions(self):
        for raw in (
            'Физика (Самостоятельная работа) Иванов И.И. (100)',
            'Физика Иванов И.И. (Самостоятельная работа) (100)',
            'Физика Иванов И.И. (100) (Самостоятельная работа)',
        ):
            with self.subTest(raw=raw):
                row, = self.parse(raw)
                self.assertEqual((row['subject'], row['teacher'], row['classroom']),
                                 ('Физика', 'Иванов И.И.', '100'))
                self.assertEqual([a['kind'] for a in row['annotations']], ['self_study'])

    def test_user_confirmed_compound_subject(self):
        with patch('parsers.SUBJECTS_SWAPS', {'РОВ': 'РОВ / Классный час'}):
            rows = parse_lesson_cell('РОВ / Классный час Иванов И.И. (100) / Петров П.П. (200)')
        self.assertEqual(len(rows), 2)
        self.assertEqual([r['subject'] for r in rows], ['РОВ / Классный час'] * 2)
        self.assertEqual([r['classroom'] for r in rows], ['100', '200'])

    def test_user_confirmed_parentheses_in_subject(self):
        subject = ('МДК 01.02 Техническая эксплуатация БВС самолетного типа, средств обеспечения '
                   'взлета и посадки, средств ДУ (пилотирования) и контроля за полетами БВС')
        row, = self.parse(subject + ' Иванов И.И. (100)')
        self.assertEqual(row['subject'], subject)
        self.assertEqual(row['annotations'], [])

    def test_file_export_does_not_double_windows_newlines(self):
        import tempfile
        from pathlib import Path
        from schedule_csv import write_schedule_file
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'preview.csv'
            write_schedule_file(path, [{'subject': 'Физика', 'raw_cell': 'Физика\nИванов И.И.'},
                                       {'subject': 'История'}])
            self.assertNotIn(b'\r\r\n', path.read_bytes())
            with path.open(encoding='utf-8-sig', newline='') as stream:
                rows = list(csv.reader(stream))
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[1][FIELDNAMES.index('raw_cell')], 'Физика\nИванов И.И.')


if __name__ == '__main__':
    unittest.main()

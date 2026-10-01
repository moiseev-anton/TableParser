import copy
import csv
import io
import json
import unittest

from schedule_csv import write_schedule


class AnnotationExportTests(unittest.TestCase):
    def test_canonical_names_and_structured_data_survive_csv_roundtrip(self):
        notes = [dict(kind='consultation', text='Консультация', raw='(Консультация перед экзаменом 1ч)', duration_hours=1),
                 dict(kind='self_study', text='Самостоятельная работа', raw='(СР)')]
        lesson = dict(subject='Физика', annotations=notes, annotation='устаревшая строка')
        before = copy.deepcopy(lesson)
        stream = io.StringIO(newline='')
        write_schedule(stream, [lesson], technical=True)
        row, = csv.DictReader(io.StringIO(stream.getvalue(), newline=''))
        self.assertEqual(row['annotation'], 'Консультация, Самостоятельная работа')
        self.assertEqual(json.loads(row['annotations']), notes)
        self.assertEqual(lesson, before)

    def test_empty_and_single_annotation(self):
        stream = io.StringIO(newline='')
        write_schedule(stream, [{}, {'annotations': []},
                                {'annotations': [{'text': 'Экзамен', 'raw': '(Экзамен)'}]}])
        rows = list(csv.DictReader(io.StringIO(stream.getvalue(), newline='')))
        self.assertEqual([r['annotation'] for r in rows], ['', '', 'Экзамен'])

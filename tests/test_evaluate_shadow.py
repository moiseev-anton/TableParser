import csv
import tempfile
import unittest
from pathlib import Path

from evaluate_shadow import read_cells, values


class ShadowTests(unittest.TestCase):
    def test_grouping_preserves_all_segments_and_distinct_occurrences(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'source.csv'
            fields = ['sheet_name', 'group', 'date', 'lesson_number', 'raw_cell',
                      'subject', 'teacher', 'classroom', 'part', 'subgroup']
            rows = [dict(zip(fields, ['1 курс','А','2026-09-01','1','Физика Иванов / Петров',
                                      'Физика', teacher,'','0',str(subgroup)]))
                    for teacher, subgroup in [('Иванов',1),('Петров',2)]]
            rows.append(dict(rows[0],lesson_number='2'))
            with path.open('w',encoding='utf-8-sig',newline='') as f:
                writer=csv.DictWriter(f,fieldnames=fields)
                writer.writeheader(); writer.writerows(rows)
            cells = read_cells(path)
            self.assertEqual(sorted(map(len,cells.values())), [1,2])

    def test_value_comparison_preserves_duplicates_and_normalizes_csv_types(self):
        row = dict(subject='Физика',teacher=None,classroom=None,part=0,subgroup=0)
        self.assertEqual(values([row]),values([dict(row,teacher='',classroom='',part='0',subgroup='0')]))
        self.assertNotEqual(values([row]),values([row,row]))

    def test_missing_columns_are_not_silently_skipped(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'source.csv'
            path.write_text('raw_cell\nФизика\n',encoding='utf-8')
            with self.assertRaises(ValueError):
                read_cells(path)

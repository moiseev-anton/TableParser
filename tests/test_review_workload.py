import tempfile
import unittest
from pathlib import Path

from extraction_review import read_json, save_json
from review_queue import item_id
from review_workload import report, summarize_items


class WorkloadTests(unittest.TestCase):
    def test_multiple_reasons_count_once_per_category(self):
        result = summarize_items([dict(raw_cell='x', status='pending',
            reasons=['unknown_teacher', 'unknown_teacher', 'missing_teacher', 'unknown_classroom', 'new_reason'])])
        self.assertEqual(result['categories'], {'teacher': 1, 'classroom': 1, 'other': 1})
        self.assertEqual(result['reasons']['unknown_teacher'], 1)

    def test_overlapping_runs_deduplicate_context_not_raw(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reviews = root / 'review'
            context = dict(sheet_name='1', group='A', date='2026-09-09', lesson_number='1')
            raw = 'Физика Иванов'
            key = item_id(raw, context)
            for number in ('01', '02'):
                directory = reviews / number
                directory.mkdir(parents=True)
                save_json(directory / (key + '.json'), dict(id=key, raw_cell=raw, context=context,
                    reasons=['unknown_teacher'], status='pending' if number == '01' else 'confirmed'))
                save_json(directory / 'run.json', dict(final_output=[dict(context, raw_cell=raw,
                    parse_source='parser'), dict(context, raw_cell=raw, parse_source='parser')]))
            report(reviews, root / 'out')
            summary = read_json(root / 'out/summary.json')
            self.assertEqual(summary['queue_appearances'], 2)
            self.assertEqual(summary['unique_occurrences']['cells'], 1)
            self.assertEqual(summary['unique_occurrences']['saved_statuses'], {'confirmed': 1})
            self.assertEqual(summary['runs'][0]['total_cells'], 1)
            self.assertEqual(summary['runs'][0]['total_lessons'], 2)

    def test_empty_run_has_null_fraction(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'review/01').mkdir(parents=True)
            save_json(root / 'review/01/run.json', dict(final_output=[]))
            report(root / 'review', root / 'out')
            self.assertIsNone(read_json(root / 'out/summary.json')['runs'][0]['queued_fraction'])

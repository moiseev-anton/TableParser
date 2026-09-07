import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from knowledge_store import KnowledgeStore
from review_queue import process_lessons, proposed, write_queue, confirm_review
from sheet import Sheet


class ReviewTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = KnowledgeStore(self.root / 'knowledge.sqlite3')
        service = SimpleNamespace(repo=SimpleNamespace(is_exists=lambda value: value in ('Иванов И.И.', '100')))
        self.ctx = SimpleNamespace(store=self.store, teacher_service=service, classroom_service=service)
        self.row = dict(subject='Физика', teacher='Опечатка И.И.', classroom='100', part=0, subgroup=0,
                        annotations=[], diagnostics=[], date='2026-09-01', lesson_number=1,
                        group='А', sheet_name='1 курс', raw_cell='Физика Опечатка И.И. (100)', notes='')

    def test_queue_confirmation_and_reparse(self):
        _, queue = process_lessons([self.row], self.ctx)
        self.assertEqual(queue[0]['reasons'], ['unknown_teacher'])
        directory = self.root / 'review'
        write_queue(directory, queue)
        path = directory / (queue[0]['id'] + '.json')
        item = json.loads(path.read_text(encoding='utf-8'))
        item['decision']['lessons'][0]['teacher'] = 'Иванов И.И.'
        item['decision']['reviewer'] = 'owner'
        item['decision']['evidence'] = 'checked source'
        path.write_text(json.dumps(item, ensure_ascii=False), encoding='utf-8')
        self.assertEqual(confirm_review(self.store, path), 'confirmed')
        output, queue = process_lessons([self.row], self.ctx)
        self.assertEqual(queue, [])
        self.assertEqual(output[0]['teacher'], 'Иванов И.И.')
        self.assertEqual(output[0]['parse_source'], 'confirmed')
        self.assertTrue(output[0]['correction_ids'])
        self.assertEqual(output[0]['raw_cell'], self.row['raw_cell'])
        later, queue = process_lessons([dict(self.row, date='2026-09-02')], self.ctx)
        self.assertEqual(later[0]['parse_source'], 'parser')
        self.assertTrue(queue)

    def test_group_scope_and_conflict_revocation(self):
        scope = {'sheet_name': '1 курс', 'group': 'А'}
        answer = proposed([dict(self.row, teacher='Иванов И.И.')])
        self.store.confirm(self.row['raw_cell'], scope, answer, 'owner', 'reusable')
        result, queue = process_lessons([dict(self.row, date='2026-10-01')], self.ctx)
        self.assertEqual(result[0]['parse_source'], 'confirmed')
        self.assertFalse(queue)
        _, other_queue = process_lessons([dict(self.row, group='Б')], self.ctx)
        self.assertTrue(other_queue)
        self.store.confirm(self.row['raw_cell'], scope, proposed([self.row]), 'owner', 'conflicting')
        result, queue = process_lessons([self.row], self.ctx)
        self.assertIn('conflicting_confirmations', queue[0]['reasons'])
        self.assertEqual(result[0]['parse_source'], 'parser')
        conflict_ids = queue[0]['conflicting_correction_ids']
        self.store.revoke(conflict_ids[-1], 'owner', 'incorrect decision')
        result, queue = process_lessons([self.row], self.ctx)
        self.assertFalse(queue)
        self.assertEqual(result[0]['teacher'], 'Иванов И.И.')
        self.assertEqual(self.store.stats()['confirmed_corrections'], 2)

    def test_replacement_changes_number_of_rows_and_allows_explicit_empty(self):
        scope = {'sheet_name': '1 курс', 'group': 'А'}
        answers = proposed([dict(self.row, teacher='Иванов И.И.', part=1),
                            dict(self.row, teacher='Иванов И.И.', part=2)])
        self.store.confirm(self.row['raw_cell'], scope, answers, 'owner', 'two parts')
        result, _ = process_lessons([self.row], self.ctx)
        self.assertEqual([row['part'] for row in result], [1, 2])
        self.store.confirm('not a lesson', scope, [], 'owner', 'header text')
        result, queue = process_lessons([dict(self.row, raw_cell='not a lesson')], self.ctx)
        self.assertEqual((result, queue), ([], []))

    def test_unfilled_decision_cannot_be_confirmed(self):
        _, items = process_lessons([self.row], self.ctx)
        directory = self.root / 'review'
        write_queue(directory, items)
        with self.assertRaises(ValueError):
            confirm_review(self.store, directory / (items[0]['id'] + '.json'))
        self.assertEqual(self.store.stats()['confirmed_corrections'], 0)

    def test_missing_classroom_is_not_automatically_an_error(self):
        result, queue = process_lessons([dict(self.row, teacher='Иванов И.И.', classroom=None)], self.ctx)
        self.assertFalse(queue)
        self.assertEqual(result[0]['review_status'], 'parsed')

    def test_parser_exception_and_empty_parse_enter_queue(self):
        for behavior in (dict(side_effect=ValueError('broken')), dict(return_value=[])):
            with patch('sheet.parse_lesson_cell', **behavior):
                lessons = Sheet('1 курс', [[], ['', '', 'А'], ['01.09', '1', self.row['raw_cell']]]).lessons
            _, queue = process_lessons(lessons, self.ctx)
            self.assertEqual(len(queue), 1)
            self.assertTrue(any(reason.startswith(('parser_error', 'empty_parse')) for reason in queue[0]['reasons']))

    def test_invalid_corrected_fields_are_rejected(self):
        for value in (dict(self.row, teacher=42), dict(self.row, diagnostics='not a list')):
            with self.assertRaises(ValueError):
                self.store.confirm(self.row['raw_cell'], {'sheet_name':'1 курс','group':'А'}, proposed([value]), 'owner', 'checked')

    def test_run_journal_preserves_original_prediction(self):
        scope = {'sheet_name': '1 курс', 'group': 'А'}
        self.store.confirm(self.row['raw_cell'], scope, proposed([dict(self.row, teacher='Иванов И.И.')]), 'owner', 'checked')
        result, queue = process_lessons([self.row], self.ctx)
        directory = self.root / 'run'
        write_queue(directory, queue, parser_output=[self.row], final_output=result)
        journal = json.loads((directory / 'run.json').read_text(encoding='utf-8'))
        self.assertEqual(journal['parser_output'][0]['teacher'], 'Опечатка И.И.')
        self.assertEqual(journal['final_output'][0]['teacher'], 'Иванов И.И.')

    def test_raw_context_edit_does_not_confirm_wrong_cell(self):
        _, items = process_lessons([self.row], self.ctx)
        items[0]['raw_cell'] = 'different cell'
        directory = self.root / 'review'
        write_queue(directory, items)
        with self.assertRaises(ValueError):
            confirm_review(self.store, directory / (items[0]['id'] + '.json'))
        self.assertEqual(self.store.stats()['confirmed_corrections'], 0)


if __name__ == '__main__':
    unittest.main()

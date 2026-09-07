import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from teacher_advisor import TeacherAdvisor, attach_teacher_suggestions
from teacher_ml import FEATURES


class AdvisorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.catalog = {1: 'Иванов И.И.', 2: 'Иванов П.П.'}
        model = dict(features=FEATURES, classes=[0, 1], coefficients=[0] * 6 + [4, 0],
                     intercept=0, catalog=self.catalog)
        self.event = dict(sheet_name='1 курс', group='А', date='2026-01-01', lesson_number='1',
                          teacher_id=2, subject='физика', ready='2026-01-02T00:00')
        for name, data in [('model.json', model), ('swaps.json', {}),
                           ('training_events.json', [self.event]), ('test_events.json', [])]:
            (self.root / name).write_text(json.dumps(data), encoding='utf-8')
        self.item = dict(context=dict(sheet_name='1 курс', group='А', date='2026-02-01', lesson_number='1'),
                         reasons=['unknown_teacher'], parser_output=[dict(teacher='Иванов', subject='Физика')],
                         decision={'lessons': [{'teacher': 'Иванов'}]})

    def test_history_ranks_homonym_without_changing_decision(self):
        before = copy.deepcopy(self.item)
        result = TeacherAdvisor(self.root, self.catalog).suggest(self.item, seen='2026-02-01T12:00')
        self.assertEqual(result['suggested_teacher'], 'Иванов П.П.')
        self.assertEqual(result['candidates'][0]['features']['group_subject_history_share'], 1)
        self.assertEqual(self.item, before)
        self.assertFalse(result['automatic_application'])

    def test_future_and_current_event_cannot_disambiguate(self):
        advisor = TeacherAdvisor(self.root, self.catalog)
        self.assertEqual(advisor.suggest(self.item, seen='2026-01-02T00:00')['status'], 'ambiguous')
        self.item['context']['date'] = self.event['date']
        self.assertEqual(advisor.suggest(self.item, seen='2026-02-01T00:00')['status'], 'ambiguous')

    def test_catalog_change_is_explicit_failure(self):
        with self.assertRaisesRegex(ValueError, 'catalog changed'):
            TeacherAdvisor(self.root, {1: 'Иванов И.И.'})

    def test_missing_extraction_and_multiple_segments_are_unsupported(self):
        advisor = TeacherAdvisor(self.root, self.catalog)
        self.item['parser_output'][0]['teacher'] = None
        self.assertEqual(advisor.suggest(self.item)['status'], 'unsupported')
        self.item['parser_output'] *= 2
        self.assertEqual(advisor.suggest(self.item)['reason'], 'multiple_segments')

    def test_missing_model_does_not_break_queue_or_mutate_decision(self):
        before = copy.deepcopy(self.item['decision'])
        with patch('config.settings.settings.TEACHER_MODEL_POINTER', self.root / 'absent.json'):
            attach_teacher_suggestions([self.item], SimpleNamespace())
        self.assertEqual(self.item['teacher_suggestion']['status'], 'unavailable')
        self.assertEqual(self.item['decision'], before)


if __name__ == '__main__':
    unittest.main()

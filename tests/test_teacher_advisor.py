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
    def test_live_confirmation_and_revocation_change_history_not_weights(self):
        record=dict(id=42,context={k:self.event[k] for k in ('sheet_name','group','date','lesson_number')},
                    output=[dict(subject='Физика',teacher='Иванов И.И.')],
                    confirmed_at='2026-01-03T00:00:00+03:00',revoked_at=None)
        live=TeacherAdvisor(self.root,self.catalog,confirmation_records=[record])
        result=live.suggest(self.item,seen='2026-02-02T12:00')
        self.assertEqual(result['suggested_teacher'],'Иванов И.И.')
        self.assertEqual(result['teacher_history_confirmation_ids'],[42])
        revoked=TeacherAdvisor(self.root,self.catalog,confirmation_records=[dict(record,
            revoked_at='2026-01-04T00:00:00+03:00')])
        next_result=revoked.suggest(self.item,seen='2026-02-02T12:00')
        self.assertEqual(next_result['teacher_history_confirmation_ids'],[])
        self.assertEqual(next_result['status'],'ambiguous')
        self.assertEqual(result['model_sha256'],next_result['model_sha256'])
        self.assertNotEqual(result['teacher_history_sha256'],next_result['teacher_history_sha256'])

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

    def test_live_addition_and_removal_do_not_disable_ranking(self):
        catalog = dict(self.catalog, **{})
        catalog[3] = 'Петров П.П.'
        advisor = TeacherAdvisor(self.root, catalog, live_catalog=True)
        result = advisor.suggest(self.item, seen='2026-02-01T12:00')
        self.assertEqual(result['suggested_teacher'], 'Иванов П.П.')
        self.assertEqual(result['catalog_changes']['added'], [3])
        self.item['parser_output'][0]['teacher'] = 'Петров П.П.'
        self.assertEqual(advisor.suggest(self.item)['suggested_teacher'], 'Петров П.П.')
        limited = TeacherAdvisor(self.root, {1:self.catalog[1]}, live_catalog=True)
        self.assertTrue(all(c['id'] != 2 for c in limited.suggest(self.item)['candidates']))

    def test_renamed_id_does_not_inherit_old_history(self):
        advisor = TeacherAdvisor(self.root, {1:self.catalog[1],2:'Петров П.П.'}, live_catalog=True)
        self.assertEqual(advisor.suggest(self.item,seen='2026-02-01T12:00')['history_events'], 0)

    def test_added_homonym_is_considered(self):
        advisor = TeacherAdvisor(self.root, {**self.catalog,3:'Иванов И.И.'}, live_catalog=True)
        self.item['parser_output'][0]['teacher'] = 'Иванов И.И.'
        self.assertEqual(advisor.suggest(self.item)['status'], 'ambiguous')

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

    def test_full_name_overrides_stronger_homonym_history(self):
        self.item['parser_output'][0]['teacher'] = 'Иванов И. И.'
        result = TeacherAdvisor(self.root, self.catalog).suggest(self.item, seen='2026-02-01T12:00')
        self.assertEqual(result['suggested_teacher'], 'Иванов И.И.')
        self.assertEqual(result['selection_basis'], 'exact_catalog_name')
        self.assertIsNone(result['score_margin'])
        self.assertFalse(result['automatic_application'])

    def test_duplicate_full_names_stay_ambiguous(self):
        catalog = {1: 'Иванов И.И.', 2: 'Иванов И.И.'}
        path = self.root/'model.json'
        model = json.loads(path.read_text(encoding='utf-8'))
        model['catalog'] = catalog
        path.write_text(json.dumps(model),encoding='utf-8')
        self.item['parser_output'][0]['teacher'] = 'Иванов И.И.'
        result = TeacherAdvisor(self.root,catalog).suggest(self.item,seen='2026-02-01T12:00')
        self.assertEqual(result['status'],'ambiguous')
        self.assertEqual(result['selection_basis'],'duplicate_exact_catalog_name')


if __name__ == '__main__':
    unittest.main()

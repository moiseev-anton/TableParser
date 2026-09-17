import copy
import unittest
from types import SimpleNamespace

from csv_teacher_proposals import prefill_teacher_proposals, decision
from dto import TeacherDTO
from repositories import TeacherRepository
from review_queue import item_id
from teacher_advisor import identification_input


class PrefillTests(unittest.TestCase):
    def setUp(self):
        self.repo = TeacherRepository()
        self.repo._set_items([TeacherDTO(1, 'Иванов Иван Иванович', 'Иванов И.И.')])
        self.context = dict(sheet_name='1', group='A', date='2026-09-10', lesson_number='1')
        self.row = dict(self.context, raw_cell='Физика Иванов', subject='Физика', teacher='Иванов',
                        part=0, subgroup=0, review_status='needs_review', parse_source='parser')
        lesson = dict(subject='Физика', teacher='Иванов', classroom=None, part=0, subgroup=0)
        self.item = dict(id=item_id(self.row['raw_cell'], self.context), status='pending',
            reasons=['unknown_teacher'], parser_output=[copy.deepcopy(lesson)], decision=dict(lessons=[lesson]),
            teacher_suggestion=dict(status='proposal', suggested_teacher='Иванов И.И.',
                selection_basis='model_ranking', score_margin=.8, model_sha256='frozen',
                candidates=[dict(id=1, teacher='Иванов И.И.', rank_score=.99,
                                features=dict(surname_similarity=1., subject_history_share=.2))]))
        self.ctx = SimpleNamespace(teacher_service=SimpleNamespace(repo=self.repo))

    def test_prefill_is_reviewable_and_does_not_mutate_parser_source(self):
        original = copy.deepcopy(self.row)
        rows = prefill_teacher_proposals([self.row], [self.item], self.ctx)
        self.assertEqual(self.row, original)
        self.assertEqual(rows[0]['teacher'], 'Иванов И.И.')
        self.assertEqual(rows[0]['teacher_original'], 'Иванов')
        self.assertEqual(rows[0]['review_status'], 'needs_review')
        self.assertEqual(self.item['parser_output'][0]['teacher'], 'Иванов')
        self.assertEqual(self.item['decision']['lessons'][0]['teacher'], 'Иванов И.И.')

    def test_tie_low_margin_no_history_and_invalid_score_keep_original(self):
        variants = [dict(status='ambiguous', suggested_teacher=None), dict(score_margin=.01)]
        for update in variants:
            item = copy.deepcopy(self.item)
            item['teacher_suggestion'].update(update)
            rows = prefill_teacher_proposals([self.row], [item], self.ctx)
            self.assertEqual(rows[0]['teacher'], 'Иванов')
        for key, value in [('rank_score', float('nan')), ('features', dict(surname_similarity=1., subject_history_share=0))]:
            item = copy.deepcopy(self.item)
            item['teacher_suggestion']['candidates'][0][key] = value
            self.assertFalse(decision(item, self.repo)[0])

    def test_confirmed_structure_and_excluded_candidate_are_not_replaced(self):
        row = dict(self.row, review_status='confirmed')
        self.assertEqual(prefill_teacher_proposals([row], [self.item], self.ctx)[0]['teacher'], 'Иванов')
        self.item['reasons'].append('unresolved_parenthesis')
        self.assertFalse(decision(self.item, self.repo)[0])
        self.item['reasons'] = ['unknown_teacher']
        self.repo._set_items([])
        self.assertFalse(decision(self.item, self.repo)[0])

    def test_exact_name_priority_is_verified_against_text(self):
        self.item['teacher_suggestion']['selection_basis'] = 'exact_catalog_name'
        self.assertFalse(decision(self.item, self.repo)[0])
        self.item['parser_output'][0]['teacher'] = 'Иванов И. И.'
        self.assertTrue(decision(self.item, self.repo)[0])

    def extraction_case(self):
        literal = copy.deepcopy(self.item['parser_output'])
        self.item['parser_output'][0].update(subject='Физика Иванов', teacher=None)
        self.item['reasons'] = ['missing_teacher']
        self.item['extraction_proposal'] = dict(status='applied_for_review', lessons=literal)
        self.row.update(parse_source='extraction_ml_proposal', extraction_model_sha256='extractor')

    def test_extraction_then_identity_preserves_both_sources(self):
        self.extraction_case()
        original = copy.deepcopy(self.item)
        request = identification_input(self.item)
        self.assertEqual(request['parser_output'][0]['teacher'], 'Иванов')
        request['parser_output'][0]['teacher'] = 'Changed'
        self.assertEqual(self.item, original)
        row = prefill_teacher_proposals([self.row], [self.item], self.ctx)[0]
        self.assertEqual(row['teacher'], 'Иванов И.И.')
        self.assertEqual(row['teacher_original'], 'Иванов')
        self.assertEqual(row['parse_source'], 'extraction_identity_proposal')
        self.assertEqual(row['review_status'], 'needs_review')
        self.assertEqual(row['extraction_model_sha256'], 'extractor')
        self.assertEqual(row['teacher_model_sha256'], 'frozen')
        self.assertIsNone(self.item['parser_output'][0]['teacher'])
        self.assertEqual(self.item['extraction_proposal']['lessons'][0]['teacher'], 'Иванов')
        self.assertEqual(self.item['decision']['lessons'][0]['teacher'], row['teacher'])

    def test_extraction_does_not_relax_identity_requirements(self):
        self.extraction_case()
        self.item['teacher_suggestion']['score_margin'] = .01
        row = prefill_teacher_proposals([self.row], [self.item], self.ctx)[0]
        self.assertEqual(row['teacher'], 'Иванов')
        self.assertEqual(row['parse_source'], 'extraction_ml_proposal')
        self.assertFalse(row['teacher_proposal_applied'])

    def test_stale_extraction_cannot_overwrite_current_row(self):
        self.extraction_case()
        self.row['teacher'] = 'Петров'
        row = prefill_teacher_proposals([self.row], [self.item], self.ctx)[0]
        self.assertEqual(row['teacher'], 'Петров')
        self.assertFalse(row['teacher_proposal_applied'])

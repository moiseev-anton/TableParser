import copy
import unittest
from unittest.mock import Mock

from extraction_identity import reconcile
from extraction_structure import build_graph, attach_ml
from parsers import parse_lesson_cell


class ExtractionIdentityTests(unittest.TestCase):
    def setUp(self):
        self.context = dict(sheet_name='1 курс', group='А', date='2026-09-01', lesson_number='1')
        self.advisor = Mock()
        self.advisor.suggest.return_value = {'status': 'ambiguous', 'suggested_teacher': None}
        self.raw = 'Физика Иванов И.И.'
        self.graph = build_graph(self.raw, parse_lesson_cell(self.raw))
        for f in self.graph['fragments']:
            f['ml_exact_agreement'] = True
        self.graph['ml_proposals'] = []

    def run_graph(self, graph):
        return reconcile(graph, self.advisor, context=self.context, seen='2026-09-01T12:00')

    def test_identity_tie_does_not_change_graph_or_pick_a_name(self):
        before = copy.deepcopy(self.graph)
        result = self.run_graph(self.graph)[0]
        self.assertEqual(result['status'], 'identity_ambiguous')
        self.assertIsNone(result['identity']['suggested_teacher'])
        self.assertEqual(self.graph, before)

    def test_boundary_disagreement_blocks_identity(self):
        self.graph['fragments'][1]['ml_exact_agreement'] = False
        self.assertEqual(self.run_graph(self.graph)[0]['status'], 'extraction_review')
        self.advisor.suggest.assert_not_called()

    def test_verified_teacher_punctuation_difference_allows_identity(self):
        teacher=next(f for f in self.graph['fragments'] if f['field']=='teacher')
        teacher['ml_exact_agreement']=False
        teacher['ml_name_format_agreement']=True
        result=self.run_graph(self.graph)[0]
        self.assertEqual(result['status'],'identity_ambiguous')
        self.assertIn('teacher_terminal_punctuation',result['formatting_agreements'])

    def test_marker_parentheses_do_not_become_a_value_disagreement(self):
        raw='Физика Иванов И.И. (2п)'
        graph=build_graph(raw,parse_lesson_cell(raw))
        for f in graph['fragments']: f['ml_exact_agreement']=f['field']!='subgroup_marker'
        graph['ml_proposals']=[dict(field='subgroup',segment=0,start=raw.index('('),end=len(raw),text='(2п)')]
        result=self.run_graph(graph)[0]
        self.assertEqual(result['other_field_differences'],[])
        self.assertIn('subgroup_marker_punctuation',result['formatting_agreements'])

    def test_missing_context_never_uses_current_time_implicitly(self):
        result = reconcile(self.graph, self.advisor)
        self.assertEqual(result[0]['status'], 'context_required')
        self.advisor.suggest.assert_not_called()

    def test_corrected_target_is_not_used_as_extracted_query(self):
        self.graph['lessons'][0]['values']['teacher'] = 'Иванов П.П.'
        self.run_graph(self.graph)
        request = self.advisor.suggest.call_args.args[0]
        self.assertEqual(request['parser_output'][0]['teacher'], 'Иванов И.И.')

    def test_missing_teacher_is_not_filled_from_reference(self):
        graph = build_graph('Физика', [dict(subject='Физика', teacher=None, classroom=None, part=0, subgroup=0)])
        self.assertIn('no_teacher', self.run_graph(graph)[0]['extraction_reasons'])
        self.advisor.suggest.assert_not_called()

    def test_shared_subject_cannot_override_conflicting_ml_subject(self):
        graph = build_graph('Физика Иванов И.И. / Петров П.П.', parse_lesson_cell('Физика Иванов И.И. / Петров П.П.'))
        for f in graph['fragments']:
            f['ml_exact_agreement'] = True
        graph['ml_proposals'] = [dict(field='subject', segment=1, start=20, end=26, text='Петров')]
        result = self.run_graph(graph)
        self.assertIn('subject_shared_local_conflict', result[1]['extraction_reasons'])

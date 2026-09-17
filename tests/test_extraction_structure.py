import unittest
from extraction_structure import attach_ml, build_graph
from parsers import parse_lesson_cell


class ExtractionStructureTests(unittest.TestCase):
    def graph(self, raw):
        return build_graph(raw, parse_lesson_cell(raw))

    def test_shared_subject_and_repeated_room_use_correct_occurrences(self):
        graph = self.graph('Физика Иванов И.И. (100) / Петров П.П. (100)')
        a, b = graph['lessons']
        bindings = lambda n: {s['target']: s for s in n['bindings']}
        self.assertEqual(bindings(a)['subject']['fragment'], bindings(b)['subject']['fragment'])
        self.assertEqual(bindings(b)['subject']['origin'], 'shared')
        self.assertNotEqual(bindings(a)['classroom']['fragment'], bindings(b)['classroom']['fragment'])

    def test_mixed_time_and_subgroups_and_duration_not_ordinal(self):
        graph = self.graph('Физика (1ч) Иванов И.И. / Петров П.П. / История (1ч) Сидоров С.С.')
        self.assertEqual([(n['part'], n['subgroup']) for n in graph['lessons']], [(1, 1), (1, 2), (2, 0)])
        self.assertEqual([b['value'] for n in graph['lessons'] for b in n['bindings'] if b['field']=='duration_hours'], [1, 1])

    def test_forward_shared_subject_and_protected_slash(self):
        graph = self.graph('Иванов И.И. / Физика Петров П.П.')
        self.assertEqual(graph['lessons'][0]['bindings'][0]['origin'], 'shared')
        self.assertEqual(len(self.graph('РОВ / Классный час')['segments']), 1)

    def test_repeated_notes_are_shared_only_with_the_current_part(self):
        graph = self.graph('Литература (СР 1ч) Иванов И.И. / История (СР 1ч) Петров П.П. / Сидоров С.С.')
        refs = [next(b['fragment'] for b in n['bindings'] if b['field']=='annotation') for n in graph['lessons']]
        self.assertNotEqual(refs[0], refs[1])
        self.assertEqual(refs[1], refs[2])
        self.assertFalse(graph['issues'])

    def test_full_subject_wins_over_shorter_alias(self):
        raw = 'РОВ / Классный час Иванов И.И.'
        graph = build_graph(raw, parse_lesson_cell(raw), {'subjects': {'РОВ': 'РОВ / Классный час'}})
        self.assertFalse(graph['issues'])

    def test_spaced_initials_keep_original_offsets(self):
        raw = 'Физика Огурцова А. Г. (100)'
        graph = self.graph(raw)
        self.assertFalse(graph['issues'])
        teacher = next(f for f in graph['fragments'] if f['field']=='teacher')
        self.assertEqual(teacher['text'], 'Огурцова А. Г.')
        self.assertEqual(raw[teacher['start']:teacher['end']], teacher['text'])

    def test_trailing_empty_slash_does_not_create_phantom_segment(self):
        graph = self.graph('Физика Иванов И.И. (100) /')
        self.assertEqual(len(graph['segments']), 1)
        self.assertFalse(graph['issues'])

    def test_absent_corrected_room_is_not_invented(self):
        raw = 'Физика Иванов И.И. (241)'
        rows = parse_lesson_cell(raw)
        rows[0]['classroom'] = '2415'
        graph = build_graph(raw, rows)
        self.assertTrue(any(i['target']=='classroom' and i['reason']=='surface_not_found' for i in graph['issues']))

    def test_ml_offsets_are_absolute_and_values_do_not_change(self):
        graph = self.graph('Физика Иванов И.И. / Петров П.П.')
        def predictor(raw):
            return [dict(field='subject',start=0,end=len(raw),text=raw)]
        result = attach_ml(graph, predictor)
        self.assertEqual(result['lessons'], graph['lessons'])
        self.assertNotIn('ml_proposals', graph)
        self.assertGreater(result['ml_proposals'][1]['start'], 0)
        with self.assertRaises(ValueError):
            attach_ml(graph, lambda raw: [dict(field='subject',start=0,end=1,text='wrong')])

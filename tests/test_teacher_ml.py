import unittest

from teacher_ml import (History, augment, candidates, feature_groups, name_parts, teacher_query,
                        swap_examples, canonical_subject, top_proposal)


class TeacherMLTests(unittest.TestCase):
    catalog = {1: 'Иванов И.И.', 2: 'Иванов П.П.', 3: 'Петров П.П.'}

    def event(self, **changes):
        row = dict(sheet_name='1 курс', group='А', subject='физика', teacher_id=1,
                   date='2026-05-01', lesson_number='1', query='Иванов', raw='Физика Иванов',
                   seen='2026-04-30T12:00', ready='2026-05-02T00:00', source='example', kind='archive')
        return dict(row, **changes)

    def test_surface_query_does_not_apply_teacher_aliases(self):
        self.assertEqual(teacher_query('Физика (Экзамен) Романенко Т.Ю. (100)'), 'Романенко Т.Ю.')
        self.assertEqual(teacher_query('Физика Гончаров'), 'Гончаров')
        self.assertEqual(name_parts('Гончаров Д.В.'), ('гончаров', 'ДВ'))

    def test_homonyms_remain_separate_candidates(self):
        ids = candidates('Иванов', self.catalog)
        self.assertEqual(set(ids[:2]), {1, 2})

    def test_future_assignments_and_same_snapshot_not_in_history(self):
        event = self.event()
        request = self.event(seen='2026-05-02T00:00', source='request')
        group, = feature_groups([event], [request], self.catalog)
        self.assertTrue(all(all(value == 0 for value in features[4:]) for features in group['features']))
        request['seen'] = '2026-05-03T00:00'
        group, = feature_groups([event], [request], self.catalog)
        features = group['features'][group['ids'].index(1)]
        self.assertEqual(features[4:7], [1, 1, 1])

    def test_history_group_and_subject_are_independent(self):
        history = History()
        history.add(self.event())
        request = self.event(group='Б', seen='2026-05-03T00:00')
        values = history.features(request, 1, self.catalog)
        self.assertEqual(values[4:7], [1, 0, 0])
        request['subject'] = 'история'
        values = history.features(request, 1, self.catalog)
        self.assertEqual(values[4:], [0, 0, 0, 0])

    def test_augmentation_is_deterministic_and_does_not_modify_label(self):
        row = self.event()
        generated = augment(row, self.catalog)
        self.assertEqual(generated, augment(row, self.catalog))
        self.assertTrue(all(event['teacher_id'] == row['teacher_id'] for event in generated))
        self.assertEqual(row['query'], 'Иванов')
        self.assertNotEqual(name_parts(generated[1]['query'])[1], 'ИИ')

    def test_swap_examples_keep_homonyms_and_do_not_invent_history(self):
        rows, skipped = swap_examples({'teachers': {'Иванов': 'Иванов И.И.',
                                      'Неизвестный': 'Неизвестный А.А.'},
                                      'groups': {'А': 'Б'}}, self.catalog)
        self.assertEqual(len(rows), 1)
        self.assertEqual(set(rows[0]['ids'][:2]), {1, 2})
        self.assertTrue(all(values[4:] == [0] * 4 for values in rows[0]['features']))
        self.assertEqual(skipped[0]['reason'], 'missing_or_ambiguous_target')

    def test_subject_alias_chain_preserves_compound_subject(self):
        swaps = {'subjects': {'Инж.': 'Инж. графика', 'Инж. графика': 'Инженерная графика',
                              'РОВ': 'РОВ / Классный час'}, 'groups': {'А': 'Б'}}
        self.assertEqual(canonical_subject('Инж.', swaps), 'инженерная графика')
        self.assertEqual(canonical_subject('РОВ', swaps), 'ров / классный час')
        self.assertEqual(canonical_subject('А', swaps), 'а')
        with self.assertRaises(ValueError):
            canonical_subject('А', {'subjects': {'А': 'Б', 'Б': 'А'}})

    def test_equal_scores_do_not_choose_homonym_by_id(self):
        order, proposal, margin = top_proposal([1, 2, 3], [0.9, 0.9, 0.1])
        self.assertIsNone(proposal)
        self.assertEqual(margin, 0)
        self.assertEqual(top_proposal([1, 2], [0.2, 0.8])[1], 2)


if __name__ == '__main__':
    unittest.main()

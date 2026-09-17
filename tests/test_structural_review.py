import unittest

from structural_review import close_to, select_diverse, tags


class StructuralReviewTests(unittest.TestCase):
    def test_shared_hour_and_subgroup_are_mixed(self):
        self.assertIn('mixed_parts_subgroups', tags('Физика (1ч) Иванов / Петров',
                     [{'part': 1, 'subgroup': 1}, {'part': 1, 'subgroup': 2}]))

    def test_slash_in_one_subject_is_not_a_second_lesson(self):
        found = tags('РОВ / Классный час', [{'part': 0, 'subgroup': 0}])
        self.assertEqual(found, {'protected_slash'})

    def test_selection_does_not_count_near_duplicates_as_new_cases(self):
        rows = [{'id': str(i), 'raw_cell': raw, 'selection_tags': ['subgroups']}
                for i, raw in enumerate(['Математика Иванов И.И. (2207) / Петров П.П.',
                                         'Математика Иванов И.И. (2208) / Петров П.П.',
                                         'Химия'])]
        selected = select_diverse(rows, 3)
        self.assertEqual(len(selected), 2)
        self.assertEqual(selected, select_diverse(list(reversed(rows)), 3))

    def test_similarity_normalizes_case_and_spacing(self):
        self.assertTrue(close_to('ФИЗИКА  Иванов', ['Физика Иванов']))
        self.assertFalse(close_to('Физика Иванов', ['История Петрова']))

    def test_note_in_next_lesson_is_not_a_trailing_note(self):
        lessons = [{'part': 1, 'annotations': [{'raw': '(СР 1ч)'}]}, {'part': 2}]
        self.assertNotIn('annotation_after_teacher', tags('Физика Иванов И.И. / История (СР 1ч) Петров П.П.', lessons))
        self.assertIn('annotation_after_teacher', tags('Физика Иванов И.И. (Консультация)', lessons))

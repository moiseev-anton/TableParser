import unittest
from teacher_names import full_name_key, full_name_occurrences


class TeacherNameTests(unittest.TestCase):
    def test_only_formatting_changes_match(self):
        self.assertEqual(full_name_key('иванов И. И'), full_name_key('Иванов И.И.'))
        self.assertIsNone(full_name_key('Иванов'))
        self.assertIsNone(full_name_key('Иванов И.'))
        self.assertIsNone(full_name_key('Тестирование ИС'))
        self.assertNotEqual(full_name_key('Иванов И.П.'),full_name_key('Иванов П.И.'))

    def test_missing_final_dot_and_homonyms(self):
        raw = 'Физика Чмирева Т.В (100) / Чмирева Т.Н. (200)'
        matches = full_name_occurrences(raw, 'Чмирева Т.В.')
        self.assertEqual([raw[a:b] for a,b in matches], ['Чмирева Т.В'])

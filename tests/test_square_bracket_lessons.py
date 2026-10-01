import unittest
from parsers import parse_lesson_cell, bracketed_lessons


class SquareBracketTests(unittest.TestCase):
    def test_owner_reported_case(self):
        raw='[Физическая культура Берлетов В.В.] Индивидуальный проект Рыжкова Г.А. (3104)'
        rows=parse_lesson_cell(raw)
        self.assertEqual([(r['subject'],r['teacher'],r['classroom'],r['part'],r['subgroup']) for r in rows],
            [('Физическая культура','Берлетов В.В.',None,1,0),
             ('Индивидуальный проект','Рыжкова Г.А.','3104',2,0)])

    def test_other_names_rooms_and_optional_separator(self):
        rows=parse_lesson_cell('[Математика Иванов И.И. (1207)] / Физика Петров П.П. (1208)')
        self.assertEqual([r['part'] for r in rows],[1,2])
        self.assertEqual([r['classroom'] for r in rows],['1207','1208'])

    def test_title_brackets_and_incomplete_blocks_are_not_separators(self):
        for raw in ('[UX/UI] Шкондина Д.А. (3305)',
                    'Физика [практикум] Иванов И.И. (1207)',
                    '[Физика Иванов И.И. Математика Петров П.П.',
                    '[Физика] Математика Петров П.П.',
                    '[Физика Иванов И.И.] Физика Петров П.П.'):
            self.assertIsNone(bracketed_lessons(raw))
        row=parse_lesson_cell('Физика [практикум] Иванов И.И. (1207)')[0]
        self.assertEqual(row['subject'],'Физика [практикум]')

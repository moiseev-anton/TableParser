import unittest

from prepare_confirmed_extraction import align_confirmed
from prepare_literal_pairs import propose


def example(raw, **lesson):
    spans, issues = align_confirmed(raw, [lesson], {})
    return dict(raw_cell=raw, lessons=[lesson], spans=spans, issues=issues)


class LiteralPairTests(unittest.TestCase):
    def test_missing_last_dot_preserves_raw_boundary(self):
        case=example('Философия Борисов В.А (1409)',subject='Философия',
                     teacher='Борисов В.А.',classroom='1409')
        pair,error=propose(case)
        self.assertIsNone(error)
        self.assertEqual(pair['literal'],'Борисов В.А')
        self.assertEqual(case['raw_cell'][pair['start']:pair['end']],'Борисов В.А')

    def test_missing_and_incorrect_initials_preserve_literal(self):
        for literal in ('Огурцова', 'Огурцова В.В.'):
            for suffix in ('', ' (3407)', ' (3407', ' 3407)'):
                case = example('Математика '+literal+suffix, subject='Математика',
                               teacher='Огурцова А.Г.', classroom='3407' if suffix else None)
                pair, reason = propose(case)
                self.assertIsNone(reason)
                self.assertEqual(pair['literal'], literal)
                self.assertEqual(case['raw_cell'][pair['start']:pair['end']], literal)
                self.assertEqual(pair['confirmed_value'], 'Огурцова А.Г.')

    def test_subject_and_room_corrections(self):
        for raw, lesson, expected in [
            ('Информатика Рыжкова Г.А. (2C)',
             dict(subject='Информатика', teacher='Рыжкова Г.А.', classroom='2С'), '2C'),
            ('Обществознание Гонтарь Т.Л. (14079)',
             dict(subject='Обществознание', teacher='Гонтарь Т.Л.', classroom='1409'), '14079'),
            ('Основы предпринимательсива Кокарева Я.Ю.',
             dict(subject='Основы предпринимательства', teacher='Кокарева Я.Ю.'),
             'Основы предпринимательсива'),
        ]:
            pair, reason = propose(example(raw, **lesson))
            self.assertIsNone(reason)
            self.assertEqual(pair['literal'], expected)

    def test_ambiguous_and_structural_cases_are_not_guessed(self):
        case = example('Огурцова Математика Огурцова',
                       subject='Математика', teacher='Огурцова А.Г.')
        self.assertEqual(propose(case)[1], 'non_unique_unclaimed_interval')
        case = example('Математика Петров', subject='Математика', teacher='Огурцова А.Г.')
        self.assertEqual(propose(case)[1], 'literal_shape_requires_review')
        case['lessons'] *= 2
        self.assertEqual(propose(case)[1], 'requires_multiple_or_structural_alignment')

    def test_anchor_must_be_literal(self):
        case = example('Математика Огурцова', subject='Математика', teacher='Огурцова А.Г.')
        case['spans'][0]['text'] = 'История'
        self.assertEqual(propose(case)[1], 'invalid_or_overlapping_anchor')

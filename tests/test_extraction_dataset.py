import unittest

from extraction_dataset import align, split_for, dataset_split


class ExtractionDatasetTests(unittest.TestCase):
    def row(self, **changes):
        return dict(dict(subject='Математика', teacher='Иванов И.И.', classroom='1207', part=0, subgroup=0), **changes)

    def test_lowercase_teacher_and_broken_room_keep_original_offsets(self):
        raw = 'Математика иванов И.И. (1207'
        spans, unresolved = align(raw, [self.row()], {})
        self.assertFalse(unresolved)
        self.assertEqual(next(s['text'] for s in spans if s['field'] == 'teacher'), 'иванов И.И.')
        for span in spans:
            self.assertEqual(raw[span['start']:span['end']], span['text'])

    def test_capitalized_subject_is_not_labeled_as_teacher(self):
        spans, unresolved = align('Тестирование ИС', [self.row(subject='Тестирование ИС',teacher=None,classroom=None)], {})
        self.assertFalse(unresolved)
        self.assertEqual([s['field'] for s in spans], ['subject'])

    def test_normalized_value_does_not_create_nonexistent_span(self):
        spans, unresolved = align('Математика Иванов И.И. (14079)', [self.row(classroom='1409')], {})
        self.assertFalse(any(s['field'] == 'classroom' for s in spans))
        self.assertIn('not_found', [r['reason'] for r in unresolved])

    def test_alias_keeps_typo_surface(self):
        spans, _ = align('Математика Ивнов И.И. (1207)', [self.row()],
                         {'teachers': {'Ивнов И.И.': 'Иванов И.И.'}})
        span = next(s for s in spans if s['field'] == 'teacher')
        self.assertEqual((span['text'],span['value']), ('Ивнов И.И.','Иванов И.И.'))

    def test_repeated_surface_is_ambiguous(self):
        _, unresolved = align('Математика Иванов И.И. / Иванов И.И.', [self.row(classroom=None)], {})
        self.assertIn('ambiguous_location', [r['reason'] for r in unresolved])

    def test_part_and_annotation_can_share_span(self):
        row = self.row(part=1)
        row['annotations'] = [{'kind':'self_study','text':'Самостоятельная работа','raw':'(СР 1ч)'}]
        spans, unresolved = align('Математика (СР 1ч) Иванов И.И. (1207)', [row], {})
        self.assertFalse(unresolved)
        self.assertTrue({'part','annotation'} <= {s['field'] for s in spans})

    def test_split_is_deterministic_for_identical_raw(self):
        self.assertEqual(split_for('Одинаковая строка'), split_for('Одинаковая строка'))

    def test_reported_cases_and_all_their_raw_duplicates_are_development_only(self):
        self.assertEqual(dataset_split('Сложная строка', {'Сложная строка'}), 'dev')
        self.assertEqual(dataset_split('Другая строка', {'Сложная строка'}), split_for('Другая строка'))


if __name__ == '__main__':
    unittest.main()

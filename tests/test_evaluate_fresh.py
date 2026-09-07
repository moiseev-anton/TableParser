import hashlib
import tempfile
import unittest
from pathlib import Path

from evaluate_fresh import choose_files, classify
from teacher_ml import identity


class FreshEvaluationTests(unittest.TestCase):
    def test_known_files_copies_and_generated_results_are_not_fresh_labels(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            known = root / 'known.csv'
            known.write_text('subject,teacher\na,b\n', encoding='utf-8')
            fresh = root / 'fresh.csv'
            fresh.write_text('subject,teacher\nx,y\n', encoding='utf-8')
            duplicate = root / 'copy.csv'
            duplicate.write_bytes(fresh.read_bytes())
            generated = root / 'generated.csv'
            generated.write_text('subject,teacher,parse_source\nx,y,parser\n', encoding='utf-8')
            selected, excluded = choose_files([known, fresh, duplicate, generated],
                                              [hashlib.sha256(known.read_bytes()).hexdigest()])
            self.assertEqual(len(selected), 1)
            self.assertIn(selected[0], [fresh, duplicate])
            self.assertEqual(len(excluded), 3)
            self.assertIn('generated_output_requires_explicit_review', [r['reason'] for r in excluded])

    def test_new_string_is_not_automatically_an_independent_event(self):
        context = dict(sheet_name='1 курс', group='А', date='2026-09-01', lesson_number='1')
        key = identity(context)
        result = classify(context, 'новая строка', {key}, {'старая строка'}, {key})
        self.assertEqual(result, dict(new_event=False, new_raw=True, previously_confirmed_event=True))
        result = classify(dict(context, date='2026-09-02'), 'старая строка', {key}, {'старая строка'}, {key})
        self.assertTrue(result['new_event'])
        self.assertFalse(result['new_raw'])


if __name__ == '__main__':
    unittest.main()

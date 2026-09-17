import copy
import unittest

from compare_extraction import compare


class ComparisonTests(unittest.TestCase):
    def row(self, raw='Физика', predicted=True):
        spans = [dict(field='subject', start=0, end=len(raw), text=raw)]
        return dict(raw_cell=raw, expected_spans=spans, predicted_spans=spans if predicted else [])

    def test_equal_total_accuracy_does_not_hide_regression(self):
        old = [self.row('Физика'), self.row('Химия', False)]
        new = [self.row('Химия'), self.row('Физика', False)]
        summary, cases = compare(old, new)
        self.assertEqual(summary['transitions']['fixed'], 1)
        self.assertEqual(summary['transitions']['regressed'], 1)
        self.assertEqual(summary['field_transitions']['subject']['regressed'], 1)
        self.assertEqual(summary['field_deltas']['subject']['f1'], 0)

    def test_mismatched_cohort_gold_and_duplicate_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Different cohorts'):
            compare([self.row()], [])
        summary, _ = compare([self.row(), self.row()], [self.row()])
        self.assertEqual(summary['cells'], 1)
        self.assertEqual(summary['duplicate_rows_removed']['before'], 1)
        with self.assertRaisesRegex(ValueError, 'Conflicting duplicate'):
            compare([self.row(), self.row(predicted=False)], [self.row()])
        changed = copy.deepcopy(self.row())
        changed['expected_spans'][0]['field'] = 'teacher'
        with self.assertRaisesRegex(ValueError, 'reference labels'):
            compare([self.row()], [changed])

    def test_both_wrong_change_is_not_counted_as_fix(self):
        old, new = self.row(predicted=False), self.row()
        new['predicted_spans'] = [dict(field='teacher', start=0, end=6, text='Физика')]
        summary, _ = compare([old], [new])
        self.assertEqual(summary['transitions']['both_wrong_changed'], 1)
        self.assertEqual(summary['field_transitions']['teacher']['regressed'], 1)

    def test_empty_has_no_accuracy(self):
        summary, _ = compare([], [])
        self.assertIsNone(summary['metrics']['after'])

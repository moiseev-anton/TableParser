import unittest
from audit_confirmations import business
from evaluate_csv_chain import outcome, reference


class EvaluationTests(unittest.TestCase):
    def test_reference_requires_scope_and_unanimity(self):
        item = dict(raw_cell='Физика Иванов', context=dict(group='A', date='2026-09-15'))
        record = dict(raw_cell=item['raw_cell'], context=dict(group='A'), output=[dict(teacher='Иванов И.И.')])
        self.assertEqual(reference([record], item), (business(record['output']), 'confirmed'))
        other = dict(record, output=[dict(teacher='Иванов И.А.')])
        self.assertEqual(reference([record, other], item), (None, 'conflict'))
        self.assertEqual(reference([dict(record, context=dict(group='B'))], item), (None, 'unreviewed'))

    def test_outcomes_separate_abstention_regression_and_unknown_truth(self):
        good, bad = [dict(teacher='Иванов И.И.')], [dict(teacher='Иванов')]
        gold = business(good)
        self.assertEqual(outcome(bad, good, gold), 'fixed')
        self.assertEqual(outcome(good, bad, gold), 'regressed')
        self.assertEqual(outcome(bad, bad, gold), 'still_wrong')
        self.assertEqual(outcome(good, good, gold), 'kept_correct')
        self.assertEqual(outcome(bad, good, None), 'unverified')

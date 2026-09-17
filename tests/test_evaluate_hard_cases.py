import unittest

from evaluate_hard_cases import differences


class HardCaseTests(unittest.TestCase):
    def test_extra_prediction_is_not_hidden_by_matching_expected(self):
        subject = dict(field='subject', start=0, end=6, text='Физика')
        extra = dict(field='teacher', start=7, end=9, text='СР')
        result = differences(dict(raw_cell='Физика СР', expected_spans=[subject],
                                  predicted_spans=[subject, extra]))
        self.assertEqual(result['missing'], [])
        self.assertEqual(result['extra'], [extra])

    def test_annotation_words_inside_hour_span_remain_a_difference(self):
        raw = '(СР 1ч)'
        expected = dict(field='part', start=4, end=6, text='1ч')
        predicted = dict(field='part', start=0, end=7, text=raw)
        result = differences(dict(raw_cell=raw, expected_spans=[expected], predicted_spans=[predicted]))
        self.assertEqual(result['missing'], [expected])
        self.assertEqual(result['extra'][0]['text'], 'СР 1ч')

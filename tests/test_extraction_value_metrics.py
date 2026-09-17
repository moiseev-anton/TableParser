import unittest

from extraction_value_metrics import value_metrics, value_span


def span(raw, text, field='annotation', offset=0):
    start = raw.index(text, offset)
    return dict(field=field, start=start, end=start + len(text), text=text)


class ValueMetricsTests(unittest.TestCase):
    def test_wrappers_and_broken_wrappers(self):
        for raw in ('(Самостоятельная работа)', '(Самостоятельная работа',
                    'Самостоятельная работа)', ' (Самостоятельная работа) '):
            with self.subTest(raw=raw):
                self.assertEqual(value_span(raw, span(raw, raw)),
                                 span(raw, 'Самостоятельная работа'))

    def test_internal_parentheses_and_protected_fields(self):
        raw = '(Консультация (повторная))'
        self.assertEqual(value_span(raw, span(raw, raw))['text'], 'Консультация (повторная)')
        for field in ('subject', 'teacher'):
            s = span(raw, raw, field)
            self.assertEqual(value_span(raw, s), s)

    def test_differences_and_repeated_occurrences_remain_errors(self):
        for raw, expected, predicted, field in (
            ('(1п) (2п)', '1п', '(2п)', 'subgroup'),
            ('(1409) (14097)', '1409', '(14097)', 'classroom'),
            ('(СР) (Ср)', 'СР', '(Ср)', 'annotation'),
        ):
            result = value_metrics([dict(raw_cell=raw,
                expected_spans=[span(raw, expected, field)],
                predicted_spans=[span(raw, predicted, field)])])
            self.assertEqual(result['exact_cells'], 0)
        raw = '(СР) / (СР)'
        result = value_metrics([dict(raw_cell=raw,
            expected_spans=[span(raw, 'СР')], predicted_spans=[span(raw, '(СР)', offset=5)])])
        self.assertEqual(result['exact_cells'], 0)

    def test_missing_extra_and_empty(self):
        self.assertIsNone(value_metrics([]))
        raw = '(СР)'
        for expected, predicted in (([], [span(raw, raw)]), ([span(raw, 'СР')], [])):
            self.assertEqual(value_metrics([dict(raw_cell=raw,
                expected_spans=expected, predicted_spans=predicted)])['exact_cells'], 0)

    def test_wrapper_match_preserves_inputs(self):
        raw = '(1п)'
        predicted = span(raw, raw, 'subgroup')
        row = dict(raw_cell=raw, expected_spans=[span(raw, '1п', 'subgroup')],
                   predicted_spans=[predicted])
        self.assertEqual(value_metrics([row])['exact_cells'], 1)
        self.assertEqual(predicted['text'], raw)

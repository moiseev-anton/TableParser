import unittest

from extraction_ml import FIELDS
from extraction_v2 import transition
from tools.audits.trace_extraction_decoding import repeated_transition


class DecoderRestrictionTests(unittest.TestCase):
    def test_ablation_allows_second_teacher_but_keeps_bio_constraint(self):
        empty = ('O',) * len(FIELDS)
        index = FIELDS.index('teacher')
        begin = list(empty)
        begin[index] = 'B'
        used = 1 << index
        self.assertIsNone(transition(empty, tuple(begin), used))
        self.assertEqual(repeated_transition(empty, tuple(begin), used), used)
        begin[index] = 'I'
        self.assertIsNone(repeated_transition(empty, tuple(begin), used))

    def test_first_span_matches_current_transition(self):
        empty = ('O',) * len(FIELDS)
        for index in range(len(FIELDS)):
            begin = list(empty)
            begin[index] = 'B'
            self.assertEqual(transition(empty, tuple(begin), 0),
                             repeated_transition(empty, tuple(begin), 0))

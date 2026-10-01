import json
import unittest
from subject_feedback import classify, extract


class SubjectFeedbackTests(unittest.TestCase):
    def test_accept_keep_custom_and_missing_segment(self):
        hint=dict(original='опечатка',candidates=[dict(subject='название')],part=0,subgroup=1)
        for final,status in [('название','accepted_candidate'),('опечатка','kept_original'),
                             ('другое','custom_correction')]:
            self.assertEqual(classify([hint],[dict(subject=final,subgroup=1)])[0]['status'],status)
        self.assertEqual(classify([hint],[])[0]['status'],'unresolved_structure')

    def test_legacy_and_new_evidence(self):
        hint=dict(original='A',candidates=[dict(subject='B')])
        lessons=[dict(subject='B')]
        legacy='CSV review hash; subject_proposals='+json.dumps([json.dumps(hint)])
        expected=classify([hint],lessons)
        self.assertEqual(extract(legacy,lessons),expected)
        self.assertEqual(extract(legacy+'; subject_feedback='+json.dumps(expected),lessons),expected)
        self.assertFalse(extract('manual decision',lessons))

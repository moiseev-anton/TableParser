import unittest
from subject_feedback_reuse import suggest


class FeedbackReuseTests(unittest.TestCase):
    def setUp(self):
        self.context=dict(sheet_name='1',group='A',date='2026-09-20',lesson_number='1')
        self.row=dict(original='опечатка',final='правильно',status='accepted_candidate',confirmation_id=1,
                      context=dict(self.context,date='2026-09-18'))
        self.index={('1','A','опечатка'):[self.row]}

    def test_scope_and_occurrence_exclusion(self):
        self.assertEqual(suggest(self.index,'опечатка',self.context)['candidates'][0]['subject'],'правильно')
        self.assertIsNone(suggest(self.index,'опечатка',dict(self.context,group='B')))
        self.assertIsNone(suggest(self.index,'опечатка',self.row['context']))

    def test_conflicting_or_kept_decisions_do_not_transfer_correction(self):
        self.index[('1','A','опечатка')].append(dict(self.row,final='опечатка',status='kept_original',confirmation_id=2))
        self.assertEqual(suggest(self.index,'опечатка',self.context)['status'],'feedback_conflict')
        self.index[('1','A','опечатка')]=[dict(self.row,final='опечатка',status='kept_original')]
        self.assertEqual(suggest(self.index,'опечатка',self.context)['status'],'feedback_kept_original')

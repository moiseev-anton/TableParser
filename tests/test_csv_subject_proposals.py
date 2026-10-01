import unittest
from csv_subject_proposals import attach
from subject_candidates import SubjectIndex
from subject_policy import SubjectPolicy
from subject_suggestions import SubjectSuggestions


class SubjectHintsTests(unittest.TestCase):
    def test_feedback_override_and_conflict_stay_review_only(self):
        record=dict(original='Истoрия',final='История',status='accepted_candidate',confirmation_id=1,
                    context=dict(sheet_name='1',group='A',date='2026-09-16',lesson_number='1'))
        feedback={('1','A','Истoрия'):[record]}
        items=[]
        row=attach([self.row],items,None,engine=self.engine,feedback=feedback)[0]
        self.assertEqual(row['subject'],'Истoрия')
        self.assertIn('scoped_csv_feedback',row['subject_proposal'])
        feedback[('1','A','Истoрия')].append(dict(record,final='Иное',confirmation_id=2))
        items=[]
        row=attach([self.row],items,None,engine=self.engine,feedback=feedback)[0]
        self.assertEqual(row['suggested_subject'],'')
        self.assertEqual(row['review_status'],'needs_review')
        self.assertIn('feedback_conflict',row['subject_proposal'])

    def setUp(self):
        self.engine=SubjectSuggestions(SubjectPolicy(SubjectIndex({'История':{},'Истoрия':{}},
            {'Истoрия':'История'}),[]))
        self.row=dict(raw_cell='Истoрия Иванов',subject='Истoрия',teacher='Иванов',classroom=None,
            sheet_name='1',group='A',date='2026-09-17',lesson_number='1',part=0,subgroup=0,
            review_status='parsed',parse_source='parser')

    def test_hint_creates_review_but_does_not_replace_subject(self):
        items=[]
        row=attach([self.row],items,None,engine=self.engine)[0]
        self.assertEqual(row['subject'],'Истoрия')
        self.assertEqual(row['suggested_subject'],'История')
        self.assertEqual(row['review_status'],'needs_review')
        self.assertEqual(items[0]['decision']['lessons'][0]['subject'],'Истoрия')
        self.assertEqual(self.row['review_status'],'parsed')

    def test_confirmed_and_correct_subjects_not_requeued(self):
        for row in (dict(self.row,review_status='confirmed'),dict(self.row,subject='История')):
            items=[]
            self.assertEqual(attach([row],items,None,engine=self.engine),[row])
            self.assertFalse(items)

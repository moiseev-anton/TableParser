import unittest
from confirmed_teacher_history import merge


class ConfirmedHistoryTests(unittest.TestCase):
    def setUp(self):
        self.ctx=dict(sheet_name='2',group='A',date='2026-09-10',lesson_number='1')
        self.row=dict(id=1,context=self.ctx,output=[dict(subject='Физика',teacher='Иванов И.И.')],
            confirmed_at='2026-09-11T10:00:00+03:00',revoked_at=None)
        self.old=dict(self.ctx,teacher_id=2,subject='физика',ready='2026-09-11T00:00')

    def run_merge(self,rows,query=None,seen='2026-09-15T12:00'):
        return merge([self.old],rows,{1:'Иванов И.И.',2:'Петров П.П.'},{},seen=seen,
                     query_context=query or dict(self.ctx,lesson_number='2'))[0]

    def test_confirmation_replaces_stale_evidence_without_duplicate_votes(self):
        result=self.run_merge([self.row,dict(self.row,id=2)])
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]['teacher_id'],1)

    def test_same_occurrence_and_conflicting_confirmations_excluded(self):
        self.assertEqual(self.run_merge([self.row],self.ctx),[])
        other=dict(self.row,id=2,output=[dict(subject='Физика',teacher='Петров П.П.')])
        self.assertEqual(self.run_merge([self.row,other]),[])

    def test_revoked_evidence_and_future_lessons_do_not_vote(self):
        self.assertEqual(self.run_merge([dict(self.row,revoked_at='2026-09-12T00:00:00+03:00')]),[])
        future=dict(self.row,context=dict(self.ctx,date='2026-09-17'))
        self.assertFalse(any(r.get('kind')=='confirmed_live' for r in self.run_merge([future])))

    def test_not_yet_confirmed_does_not_override_history(self):
        self.assertEqual(self.run_merge([self.row],seen='2026-09-11T09:00'),[self.old])

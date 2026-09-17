import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from knowledge_store import KnowledgeStore
from review_queue import process_lessons
from verified_warning_reuse import reuse
from verified_warning_reuse import support


class WarningTests(unittest.TestCase):
    def setUp(self):
        self.row=dict(subject='Основы (пилотирования)',teacher='Иванов И.И.',classroom='1207',
                      part=0,subgroup=0,annotations=[],diagnostics=['unresolved_parenthesis'])
        self.raw='Основы (пилотирования) Иванов И.И. (1207)'
        self.context=dict(sheet_name='1',group='А',date='2026-09-20')
        self.record=dict(id=1,raw_cell=self.raw,context=dict(self.context,date='2026-09-01'),output=[dict(self.row,diagnostics=[])])

    def check(self,records=None,rows=None,reasons=None):
        return support(records if records is not None else [self.record],self.raw,self.context,
                       rows or [self.row],reasons or ['unresolved_parenthesis'])

    def test_same_values_new_date_and_diagnostic_difference(self):
        self.assertEqual(self.check(),[1])

    def test_other_errors_and_changed_values_never_suppressed(self):
        self.assertEqual(self.check(reasons=['unresolved_parenthesis','unknown_teacher']),[])
        for field,value in [('teacher','Петров'),('classroom','1208'),('part',1),('annotations',[{'kind':'exam'}])]:
            self.assertEqual(self.check(rows=[dict(self.row,**{field:value})]),[])

    def test_no_history_conflict_and_other_group(self):
        self.assertEqual(self.check(records=[]),[])
        other=dict(self.record,id=2,output=[dict(self.row,teacher='Петров')])
        self.assertEqual(self.check(records=[self.record,other]),[])
        self.record['context']['group']='Б'
        self.assertEqual(self.check(),[])

    def test_broken_or_nonliteral_subject_refused(self):
        for subject in ('Основы (пилотирования','Другой (предмет)'):
            self.row['subject']=subject
            self.record['output']=[dict(self.row)]
            self.assertEqual(self.check(),[])

    def test_queue_removal_keeps_input_and_revocation_restores_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=KnowledgeStore(Path(tmp)/'db')
            ctx=SimpleNamespace(store=store,teacher_service=SimpleNamespace(repo=SimpleNamespace(is_exists=lambda s:True)),
                                classroom_service=SimpleNamespace(repo=SimpleNamespace(is_exists=lambda s:True)))
            store.confirm(self.raw,dict(self.context,date='2026-09-01',lesson_number='1'),
                          self.record['output'],'owner','checked')
            row=dict(self.row,raw_cell=self.raw,lesson_number='1',**self.context)
            rows,items=process_lessons([row],ctx)
            result,queue=reuse(rows,items,ctx)
            self.assertEqual(queue,[])
            self.assertEqual(result[0]['review_status'],'parsed')
            self.assertEqual(result[0]['teacher'],row['teacher'])
            self.assertEqual(row['diagnostics'],['unresolved_parenthesis'])
            store.revoke(1,'owner','wrong')
            result,queue=reuse(rows,items,ctx)
            self.assertEqual(len(queue),1)

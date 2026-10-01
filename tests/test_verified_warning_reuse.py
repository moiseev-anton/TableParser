import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from knowledge_store import KnowledgeStore
from review_queue import process_lessons
from verified_warning_reuse import reuse
from verified_warning_reuse import support
from verified_warning_reuse import absent_teacher_support
from verified_warning_reuse import layout_parentheses_support


class WarningTests(unittest.TestCase):
    def test_parenthesis_review_transfers_only_spacing_and_literal_room_changes(self):
        row=dict(subject='Основы (пилотирования)',teacher='Иванов И.И.',classroom='2104',part=0,subgroup=0,annotations=[])
        context=dict(sheet_name='1',group='А')
        record=dict(id=1,context=context,raw_cell='Основы (пилотирования) Иванов И.И. (1406)',output=[dict(row,classroom='1406')])
        raw='Основы (пилотирования)  Иванов И.И. (2104)'
        def check(history=None, current=None, text=None, reasons=None):
            return layout_parentheses_support(history if history is not None else [record], text or raw,
                context,[current or row],reasons or ['unresolved_parenthesis'])
        self.assertEqual(check(),[1])
        self.assertEqual(check(current=dict(row,classroom=None),text='Основы (пилотирования) Иванов И.И.'),[1])
        self.assertEqual(check(current=dict(row,subject='Основы  (пилотирования)'),text=raw.replace('Основы (','Основы  (')),[1])
        self.assertEqual(check(text=raw.replace('И.И.','И.И')),[])
        self.assertEqual(check(text=raw.replace('(2104)','(2104')),[])
        self.assertEqual(check(reasons=['unresolved_parenthesis','unknown_classroom']),[])
        self.assertEqual(check([dict(record,context=dict(context,group='Б'))]),[])
        for field,value in [('teacher','Петров'),('subject','Основы (другого)'),('part',1),('annotations',[{'kind':'exam'}])]:
            self.assertEqual(check([record,dict(record,id=2,output=[dict(row,**{field:value})])]),[])
        self.assertEqual(check([dict(record,output=[dict(row,classroom='9999')])]),[])

    def test_confirmed_absence_requires_exact_consistent_values(self):
        row=dict(subject='РОВ / Классный час',teacher=None,classroom=None,part=0,subgroup=0,annotations=[])
        context=dict(sheet_name='1',group='А',date='2026-09-25')
        record=dict(id=1,raw_cell=row['subject'],context=dict(context,date='2026-09-01'),output=[row])
        def check(records=None, current=None, reasons=None, raw=None, scope=None):
            return absent_teacher_support(records if records is not None else [record],raw or row['subject'],
                scope or context,[current or row],reasons or ['missing_teacher'])
        self.assertEqual(check(),[1])
        self.assertEqual(check(records=[]),[])
        self.assertEqual(check(raw='РОВ/Классный час'),[])
        self.assertEqual(check(scope=dict(context,group='Б')),[])
        self.assertEqual(check(scope=dict(context,sheet_name='2')),[])
        self.assertEqual(check(reasons=['missing_teacher','unknown_classroom']),[])
        for field,value in [('subject','Другой'),('teacher','Иванов'),('classroom','100'),('part',1),
                            ('subgroup',1),('annotations',[{'kind':'exam'}]),('diagnostics',['unresolved_parenthesis'])]:
            self.assertEqual(check(current=dict(row,**{field:value})),[])
        self.assertEqual(check(records=[record,dict(record,id=2,output=[dict(row,teacher='Иванов')])]),[])
        self.assertEqual(check(records=[dict(record,output=[row,row])]),[])

    def test_absence_runtime_revocation_and_no_value_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=KnowledgeStore(Path(tmp)/'db')
            context=dict(sheet_name='1',group='А',date='2026-09-25',lesson_number='1')
            lesson=dict(subject='РОВ / Классный час',teacher=None,classroom=None,part=0,subgroup=0,annotations=[],diagnostics=[])
            store.confirm(lesson['subject'],dict(context,date='2026-09-01'),[lesson],'owner','checked')
            ctx=SimpleNamespace(store=store,teacher_service=None,classroom_service=None)
            rows,items=process_lessons([dict(lesson,**context,raw_cell=lesson['subject'])],ctx)
            result,queue=reuse(rows,items,ctx)
            self.assertFalse(queue)
            self.assertEqual(result[0]['automatic_review_rule'],'verified_absent_teacher_v1')
            self.assertEqual(rows[0]['review_status'],'needs_review')
            for field,value in lesson.items():self.assertEqual(result[0][field],value)
            store.revoke(1,'owner','mistake')
            self.assertEqual(len(reuse(rows,items,ctx)[1]),1)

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
            moved=dict(row,classroom='1208',raw_cell=self.raw.replace('(1207)','(1208)'))
            moved_rows,moved_items=process_lessons([moved],ctx)
            moved_result,moved_queue=reuse(moved_rows,moved_items,ctx)
            self.assertFalse(moved_queue)
            self.assertEqual(moved_result[0]['classroom'],'1208')
            self.assertEqual(moved_result[0]['automatic_review_rule'],'verified_subject_parentheses_layout_v1')
            store.revoke(1,'owner','wrong')
            result,queue=reuse(rows,items,ctx)
            self.assertEqual(len(queue),1)
            self.assertEqual(len(reuse(moved_rows,moved_items,ctx)[1]),1)

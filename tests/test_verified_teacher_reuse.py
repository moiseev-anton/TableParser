import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from knowledge_store import KnowledgeStore
from review_queue import process_lessons
from verified_teacher_reuse import reuse
from verified_teacher_reuse import choose


class TeacherReuseTests(unittest.TestCase):
    def setUp(self):
        self.raw='Физика Иванов В.И. (1207)'
        self.context=dict(sheet_name='1',group='А',date='2026-09-20')
        self.row=dict(subject='Физика',teacher='Иванов В.И.',classroom='1207',part=0,subgroup=0,annotations=[])
        self.record=dict(id=1,raw_cell=self.raw,context=dict(self.context,date='2026-09-01'),
                         output=[dict(self.row,teacher='Иванов И.В.')])
        self.catalog={1:'Иванов И.В.'}

    def call(self, records=None, reasons=None):
        return choose(records if records is not None else [self.record],self.raw,self.context,
                      [self.row],reasons or ['unknown_teacher'],self.catalog)

    def test_initial_typo_and_surname_only(self):
        self.assertEqual(self.call()['teacher'],'Иванов И.В.')
        self.row['teacher']='Иванов'
        self.raw='Физика Иванов (1207)'
        self.record['raw_cell']=self.raw
        self.assertEqual(self.call()['teacher'],'Иванов И.В.')

    def test_new_homonym_removed_target_and_valid_source_block(self):
        for catalog in ({1:'Иванов И.В.',2:'Иванов П.П.'},{2:'Петров И.В.'},
                        {1:'Иванов И.В.',2:'Иванов И.В.'},{1:'Иванов В.И.'},
                        {1:'Иванов И.В.',2:'Иванов'}):
            self.catalog=catalog
            self.assertIsNone(self.call())

    def test_conflict_other_group_other_values_or_reason_block(self):
        self.assertIsNone(self.call(records=[]))
        self.assertIsNone(self.call(reasons=['unknown_teacher','unknown_classroom']))
        other=dict(self.record,id=2,output=[dict(self.row,teacher='Иванов П.П.')])
        self.assertIsNone(self.call(records=[self.record,other]))
        self.row['subject']='Другой предмет'
        self.assertIsNone(self.call())
        self.row['subject']='Физика'; self.context['group']='Б'
        self.assertIsNone(self.call())

    def test_different_or_missing_room_reuses_teacher_only(self):
        for room,raw in [('2303','Физика Иванов В.И. (2303)'),(None,'Физика Иванов В.И.')]:
            self.row['classroom']=room; self.raw=raw
            self.assertEqual(self.call()['teacher'],'Иванов И.В.')
            self.assertEqual(self.row['classroom'],room)

    def test_different_original_initials_and_hidden_conflict_block(self):
        self.record['raw_cell']='Физика Иванов П.П. (1207)'
        self.assertIsNone(self.call())
        self.record['raw_cell']='Физика Иванов В.И. (1207)'
        other=dict(self.record,id=2,raw_cell='Физика Иванов В.И. (2303)',
                   output=[dict(self.row,classroom='2303',teacher='Иванов П.П.')])
        self.assertIsNone(self.call(records=[self.record,other]))

    def test_runtime_preserves_input_and_revocation_disables_reuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=KnowledgeStore(Path(tmp)/'db')
            store.confirm(self.raw,dict(self.context,date='2026-09-01',lesson_number='1'),
                          self.record['output'],'owner','checked')
            repo=SimpleNamespace(items=[SimpleNamespace(id=1,short_name='Иванов И.В.')],
                                 is_exists=lambda s:s=='Иванов И.В.')
            ctx=SimpleNamespace(store=store,teacher_service=SimpleNamespace(repo=repo),
                classroom_service=SimpleNamespace(repo=SimpleNamespace(is_exists=lambda s:True)))
            row=dict(self.row,raw_cell=self.raw,lesson_number='1',**self.context)
            rows,items=process_lessons([row],ctx)
            result,queue=reuse(rows,items,ctx)
            self.assertEqual(queue,[])
            self.assertEqual(result[0]['teacher'],'Иванов И.В.')
            self.assertEqual(result[0]['review_status'],'parsed')
            self.assertEqual(result[0]['teacher_original'],'Иванов В.И.')
            self.assertEqual(row['teacher'],'Иванов В.И.')
            store.revoke(1,'owner','incorrect')
            self.assertEqual(len(reuse(rows,items,ctx)[1]),1)

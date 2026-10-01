import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from dto import ClassroomDTO
from knowledge_store import KnowledgeStore
from review_queue import item_id
from verified_classroom_reuse import reuse, numeric_target


class VerifiedRoomTests(unittest.TestCase):
    def test_numeric_memory_requires_distinct_consistent_occurrences(self):
        import copy
        context=dict(sheet_name='1',group='A',date='2026-09-23',lesson_number='1')
        raw='Физика Иванов (14079)'
        row=dict(subject='Физика',teacher='Иванов',classroom='14079',part=0,subgroup=0,annotations=[])
        records=[dict(id=i,raw_cell=raw,context=dict(context,date=day),output=[dict(row,classroom='1409')])
                 for i,day in enumerate(('2026-09-16','2026-09-17'),1)]
        catalog=[ClassroomDTO(1,'1409')]
        def choose(rs=records, r=row, rooms=catalog):
            return numeric_target(rs,raw,context,r,rooms)
        self.assertEqual(choose(),'1409')
        self.assertIsNone(choose(records[:1]))
        self.assertIsNone(choose([records[0],records[0]]))
        for change in ('teacher','subject','classroom','part'):
            altered=copy.deepcopy(records)
            altered[1]['output'][0][change]='other'
            self.assertIsNone(choose(altered))
        altered=copy.deepcopy(records)
        altered[1]['context']['group']='B'
        self.assertIsNone(choose(altered))
        self.assertIsNone(choose(rooms=catalog+[ClassroomDTO(2,'14079')]))
        self.assertIsNone(choose(rooms=catalog+[ClassroomDTO(2,'1409')]))
        self.assertIsNone(choose(rooms=[]))
        self.assertIsNone(choose(r=dict(row,classroom='241')))

    def test_numeric_reuse_keeps_other_reasons_and_obeys_revocations(self):
        with tempfile.TemporaryDirectory() as temp:
            store=KnowledgeStore(Path(temp)/'db.sqlite3')
            context=dict(sheet_name='1',group='A',date='2026-09-23',lesson_number='1')
            raw='Физика Иванов (14079)'
            lesson=dict(subject='Физика',teacher='Иванов',classroom='1409',part=0,subgroup=0,annotations=[])
            for day in ('2026-09-16','2026-09-17'):
                store.confirm(raw,dict(context,date=day),[lesson],'owner','review')
            row=dict(lesson,**context,raw_cell=raw,classroom='14079',review_status='needs_review')
            item=dict(id=item_id(raw,context),status='pending',raw_cell=raw,context=context,
                reasons=['unknown_classroom','unknown_teacher'],decision=dict(lessons=[row]))
            ctx=SimpleNamespace(store=store,classroom_service=SimpleNamespace(repo=SimpleNamespace(items=[ClassroomDTO(1,'1409')])))
            result,queue=reuse([row],[item],ctx)
            self.assertEqual(result[0]['classroom'],'1409')
            self.assertEqual(queue[0]['reasons'],['unknown_teacher'])
            self.assertEqual(row['classroom'],'14079')
            with store.connect() as db:
                ident=db.execute('SELECT id FROM confirmed_corrections LIMIT 1').fetchone()[0]
            store.revoke(ident,'owner','mistake')
            self.assertEqual(reuse([row],[item],ctx)[0][0]['classroom'],'14079')

    def test_reuse_respects_conflicts_catalog_and_revocation(self):
        with tempfile.TemporaryDirectory() as temp:
            store=KnowledgeStore(Path(temp)/'db.sqlite3')
            context=dict(sheet_name='1',group='A',date='2026-09-23',lesson_number='1')
            raw='Физика Иванов (2C)'
            lesson=dict(subject='Физика',teacher='Иванов',classroom='2С',part=0,subgroup=0,annotations=[])
            store.confirm(raw,dict(context,date='2026-09-16'),[lesson],'owner','review')
            row=dict(lesson,**context,raw_cell=raw,classroom='2C',review_status='needs_review')
            item=dict(id=item_id(raw,context),status='pending',raw_cell=raw,context=context,
                reasons=['unknown_classroom'],parser_output=[dict(row)],decision=dict(lessons=[dict(row)]))
            repo=SimpleNamespace(items=[ClassroomDTO(1,'2С')])
            ctx=SimpleNamespace(store=store,classroom_service=SimpleNamespace(repo=repo))
            result,queue=reuse([row],[item],ctx)
            self.assertEqual(result[0]['classroom'],'2С')
            self.assertEqual(result[0]['review_status'],'parsed')
            self.assertFalse(queue)
            item['reasons'].append('unknown_teacher')
            result,queue=reuse([row],[item],ctx)
            self.assertEqual(queue[0]['reasons'],['unknown_teacher'])
            self.assertEqual(queue[0]['parser_output'][0]['classroom'],'2C')
            repo.items.append(ClassroomDTO(2,'2С'))
            self.assertEqual(reuse([row],[item],ctx)[0][0]['classroom'],'2C')
            repo.items.pop()
            with store.connect() as db:
                ident=db.execute('SELECT id FROM confirmed_corrections').fetchone()[0]
            store.revoke(ident,'owner','mistake')
            self.assertEqual(reuse([row],[item],ctx)[0][0]['classroom'],'2C')

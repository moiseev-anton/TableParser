import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from knowledge_store import KnowledgeStore
from review_queue import process_lessons
from verified_teacher_reuse import reuse as teacher
from verified_warning_reuse import reuse as warning


class ChainTests(unittest.TestCase):
    def test_full_chain_and_partial_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=KnowledgeStore(Path(tmp)/'db')
            repo=SimpleNamespace(items=[SimpleNamespace(id=1,short_name='Иванов И.В.')],
                                 is_exists=lambda s:s=='Иванов И.В.')
            ctx=SimpleNamespace(store=store,teacher_service=SimpleNamespace(repo=repo),
                classroom_service=SimpleNamespace(repo=SimpleNamespace(is_exists=lambda s:True)))
            raw='Основы (пилотирования) Иванов В.И. (1207)'
            lesson=dict(subject='Основы (пилотирования)',teacher='Иванов И.В.',classroom='1207',
                        part=0,subgroup=0,annotations=[],diagnostics=[])
            context=dict(sheet_name='1',group='А',date='2026-09-01',lesson_number='1')
            store.confirm(raw,context,[lesson],'owner','checked')
            source=dict(lesson,teacher='Иванов В.И.',raw_cell=raw,
                        diagnostics=['unresolved_parenthesis'],**dict(context,date='2026-09-20'))
            rows,items=process_lessons([source],ctx)
            first,pending=teacher(rows,items,ctx)
            self.assertEqual(pending[0]['reasons'],['unresolved_parenthesis'])
            self.assertEqual(pending[0]['decision']['lessons'][0]['teacher'],'Иванов И.В.')
            self.assertEqual(items[0]['parser_output'][0]['teacher'],'Иванов В.И.')
            result,queue=warning(first,pending,ctx)
            self.assertEqual(queue,[])
            self.assertEqual(result[0]['review_status'],'parsed')
            self.assertEqual(len(result[0]['automatic_review_rule'].split(';')),2)
            self.assertEqual(source['teacher'],'Иванов В.И.')
            # Literal room changes now allow both identity and parentheses reuse.
            source.update(raw_cell=raw.replace('1207','2303'),classroom='2303')
            rows,items=process_lessons([source],ctx)
            result,queue=warning(*teacher(rows,items,ctx),ctx)
            self.assertEqual(result[0]['teacher'],'Иванов И.В.')
            self.assertEqual(result[0]['classroom'],'2303')
            self.assertEqual(result[0]['review_status'],'parsed')
            self.assertFalse(queue)
            self.assertIn('verified_subject_parentheses_layout_v1',result[0]['automatic_review_rule'])
            store.revoke(1,'owner','wrong')
            rows,items=process_lessons([source],ctx)
            result,queue=warning(*teacher(rows,items,ctx),ctx)
            self.assertEqual(result[0]['teacher'],'Иванов В.И.')
            self.assertEqual(set(queue[0]['reasons']),{'unknown_teacher','unresolved_parenthesis'})

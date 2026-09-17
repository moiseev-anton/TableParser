import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from knowledge_store import KnowledgeStore
from repeated_confirmations import suggest, prefill_repeated_confirmations
from review_queue import process_lessons
from csv_review import apply


class RepeatedTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = KnowledgeStore(Path(tmp.name)/'test.db')
        self.context = dict(sheet_name='1 курс', group='А', date='2026-09-01', lesson_number='1')
        self.lesson = dict(subject='Физика', teacher='Иванов И.И.', classroom='1207', part=0, subgroup=0)
        self.raw = 'Физика Иванов (1207)'

    def confirm(self, teacher='Иванов И.И.'):
        self.store.confirm(self.raw,self.context,[dict(self.lesson,teacher=teacher)],'owner','checked')

    def test_proposal_does_not_broaden_confirmation_and_conflicts_block(self):
        self.confirm()
        later = dict(self.context,date='2026-09-08')
        self.assertIsNotNone(suggest(self.store,self.raw,later))
        self.assertEqual(self.store.lookup_applicable(self.raw,later)['status'],'missing')
        self.assertIsNone(suggest(self.store,self.raw,dict(later,group='Б')))
        self.assertIsNone(suggest(self.store,self.raw+' ',later))
        self.context['date']='2026-09-03'
        self.confirm('Иванов П.П.')
        self.assertIsNone(suggest(self.store,self.raw,later))

    def test_prefill_requires_review_and_respects_catalog_exclusion(self):
        self.confirm()
        ctx = SimpleNamespace(store=self.store,
            teacher_service=SimpleNamespace(repo=SimpleNamespace(is_exists=lambda s:s=='Иванов И.И.')),
            classroom_service=SimpleNamespace(repo=SimpleNamespace(is_exists=lambda s:True)))
        row = dict(self.lesson,teacher='Иванов',raw_cell=self.raw,**dict(self.context,date='2026-09-08'))
        rows,items=process_lessons([row],ctx)
        result=prefill_repeated_confirmations(rows,items,ctx)
        self.assertEqual(result[0]['teacher'],'Иванов И.И.')
        self.assertEqual(result[0]['review_status'],'needs_review')
        self.assertEqual(rows[0]['teacher'],'Иванов')
        ctx.teacher_service.repo.is_exists=lambda s:False
        rows,items=process_lessons([row],ctx)
        self.assertEqual(prefill_repeated_confirmations(rows,items,ctx)[0]['teacher'],'Иванов')

    def test_explicit_group_scope_and_conflict_protection(self):
        self.confirm()
        context={k:self.context[k] for k in ('sheet_name','group')}
        plan=dict(raw_cell=self.raw,context=context,lessons=[self.lesson],comment='all repeats')
        apply(self.store,[plan],'owner','hash')
        self.assertEqual(self.store.lookup_applicable(self.raw,dict(self.context,date='2026-09-08'))['status'],'confirmed')
        with self.assertRaisesRegex(ValueError,'конфликтует'):
            apply(self.store,[dict(plan,lessons=[dict(self.lesson,teacher='Петров П.П.')])],'owner','hash2')

    def test_revoked_confirmation_is_not_reused(self):
        self.confirm()
        proposal=suggest(self.store,self.raw,self.context)
        self.store.revoke(proposal['correction_ids'][0],'owner','incorrect')
        self.assertIsNone(suggest(self.store,self.raw,self.context))

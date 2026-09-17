import copy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from csv_extraction_proposals import prefill, load_predictor
from csv_review import inspect, apply
from extraction_review import read_json, save_json
from knowledge_store import KnowledgeStore
from review_queue import item_id
from schedule_csv import write_schedule_file


class ExtractionProposalTests(unittest.TestCase):
    def setUp(self):
        self.context=dict(date='2026-09-20',lesson_number='1',sheet_name='1',group='А')
        self.raw='Физика Иванов (1207)'
        self.row=dict(self.context,raw_cell=self.raw,subject=self.raw,teacher=None,classroom=None,
                      annotations=[],diagnostics=[],part=0,subgroup=0,review_status='needs_review',parse_source='parser')
        self.item=dict(id=item_id(self.raw,self.context),raw_cell=self.raw,context=self.context,status='pending',
                       reasons=['missing_teacher'],parser_output=[copy.deepcopy(self.row)],
                       decision=dict(lessons=[copy.deepcopy(self.row)],reviewer='',evidence=''))
        self.spans=[dict(field=f,start=a,end=b,text=self.raw[a:b]) for f,a,b in
                    [('subject',0,6),('teacher',7,13),('classroom',15,19)]]
        self.ctx=SimpleNamespace(teacher_service=None,classroom_service=None)

    def call(self):
        return prefill([self.row],[self.item],self.ctx,predict=lambda raw:self.spans,model_sha256='test-sha')

    def test_csv_json_agree_and_original_remains(self):
        result=self.call()[0]
        self.assertEqual(result['teacher'],'Иванов')
        self.assertEqual(result['review_status'],'needs_review')
        self.assertEqual(self.item['decision']['lessons'][0]['classroom'],'1207')
        self.assertIsNone(self.row['teacher'])
        self.assertIsNone(self.item['parser_output'][0]['teacher'])

    def test_verified_or_structural_cases_not_overwritten(self):
        for source in ('confirmed','verified_teacher_reuse','prior_confirmation_proposal'):
            self.row['parse_source']=source
            self.assertIsNone(self.call()[0]['teacher'])
        self.row['parse_source']='parser'; self.item['reasons']=['conflicting_confirmations']
        self.assertIsNone(self.call()[0]['teacher'])
        self.item['reasons']=['missing_teacher']; self.row['part']=1
        self.assertIsNone(self.call()[0]['teacher'])

    def test_invalid_missing_tokens_and_known_entity_protection(self):
        self.spans=self.spans[:1]
        self.assertIsNone(self.call()[0]['teacher'])
        self.assertEqual(self.item['extraction_proposal']['status'],'rejected')
        self.setUp()
        self.row['teacher']='Петров П.П.'
        self.ctx.teacher_service=SimpleNamespace(repo=SimpleNamespace(is_exists=lambda s:True))
        self.assertEqual(self.call()[0]['teacher'],'Петров П.П.')

    def test_unavailable_model_keeps_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            result=prefill([self.row],[self.item],self.ctx,config_path=Path(tmp)/'missing')
            self.assertEqual(result,[self.row])
            self.assertEqual(self.item['extraction_proposal']['status'],'unavailable')
            p=Path(tmp)/'disabled.json'; save_json(p,dict(enabled=False))
            self.assertEqual(load_predictor(p),(None,None))

    def test_confirmation_saves_extraction_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            row=self.call()[0]; row['review_action']='confirm'
            path=Path(tmp)/'schedule.csv'; write_schedule_file(path,[row])
            plans,warnings=inspect(path)
            self.assertEqual(warnings,[])
            store=KnowledgeStore(Path(tmp)/'db')
            apply(store,plans,'owner','csv-sha')
            checked=store.lookup_applicable(self.raw,self.context)
            self.assertEqual(checked['status'],'confirmed')
            evidence=store.correction(checked['correction_ids'][0])['evidence']
            self.assertIn('test-sha',evidence)
            self.assertIn('extraction_original',evidence)

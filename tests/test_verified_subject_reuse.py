import json
import unittest

from csv_subject_proposals import attach
from review_queue import item_id, proposed, CONTEXT_FIELDS
from subject_candidates import SubjectIndex
from subject_policy import SubjectPolicy
from subject_suggestions import SubjectSuggestions
from verified_subject_reuse import choose, POLICY


class VerifiedSubjectTests(unittest.TestCase):
    def setUp(self):
        self.source='Основы предпринимательсива'
        self.target='Основы предпринимательства'
        self.policy=SubjectPolicy(SubjectIndex({self.target:{}},{}),[])
        self.engine=SubjectSuggestions(self.policy)
        self.row=dict(raw_cell=self.source+' Кокарева Я.Ю. (2С)',subject=self.source,
                      teacher='Кокарева Я.Ю.',classroom='2С',sheet_name='1 курс',group='11 ТРС',
                      date='2026-09-21',lesson_number='3',part=0,subgroup=0,
                      review_status='parsed',parse_source='parser')
        self.record=dict(original=self.source,final=self.target,status='accepted_candidate',
                         confirmation_id=73,context=dict(sheet_name='1 курс',group='11 ТРС',
                                                         date='2026-09-19',lesson_number='1'))
        self.scope=('1 курс','11 ТРС',self.source)
        self.feedback={self.scope:[self.record]}

    def run_attach(self, rows=None, items=None, automatic=True):
        items=[] if items is None else items
        result=attach(rows or [self.row],items,None,engine=self.engine,
                      feedback=self.feedback,automatic=automatic)
        return result,items

    def test_opt_in_and_repeat_with_new_room_teacher_date(self):
        result,items=self.run_attach(automatic=False)
        self.assertEqual(result[0]['subject'],self.source)
        self.assertEqual(result[0]['review_status'],'needs_review')
        row=dict(self.row,teacher='Другой И.И.',classroom='9999')
        result,items=self.run_attach([row])
        self.assertEqual(result[0]['subject'],self.target)
        self.assertEqual(result[0]['teacher'],row['teacher'])
        self.assertEqual(result[0]['classroom'],'9999')
        self.assertEqual(result[0]['review_status'],'parsed')
        self.assertFalse(items)
        self.assertEqual(json.loads(result[0]['prior_confirmation_ids']),[73])
        self.assertEqual(row['subject'],self.source)

    def test_other_scope_current_occurrence_and_no_evidence(self):
        for context in (dict(self.row,group='Другая'),dict(self.row,sheet_name='2 курс'),self.record['context']):
            self.assertIsNone(choose(self.feedback,self.source,context,self.policy))
        self.assertIsNone(choose({},self.source,self.row,self.policy))

    def test_conflicts_custom_kept_and_chains_block(self):
        for status in ('kept_original','custom_correction','unresolved_structure'):
            feedback={self.scope:[dict(self.record,status=status)]}
            self.assertIsNone(choose(feedback,self.source,self.row,self.policy))
        for final in (self.source,'Другое название'):
            feedback={self.scope:[self.record,dict(self.record,final=final)]}
            self.assertIsNone(choose(feedback,self.source,self.row,self.policy))
        self.feedback[('1 курс','11 ТРС',self.target)]=[dict(self.record,final='Иной предмет')]
        self.assertIsNone(choose(self.feedback,self.source,self.row,self.policy))

    def test_module_changes_and_explicit_distinction_block(self):
        source='ПП.01 Призводственная практика'
        target='ПП.11 Производственная практика'
        feedback={('1 курс','11 ТРС',source):[dict(self.record,original=source,final=target)]}
        self.assertIsNone(choose(feedback,source,self.row,self.policy))
        self.policy.distinct.add(frozenset((self.source,self.target)))
        self.assertIsNone(choose(self.feedback,self.source,self.row,self.policy))

    def test_preserves_other_review_reasons_and_provenance(self):
        row=dict(self.row,review_status='needs_review',parse_source='extraction_ml_proposal',
                 automatic_review_rule='older_rule',prior_confirmation_ids='[5]')
        context={k:str(row[k]) for k in CONTEXT_FIELDS}
        item=dict(id=item_id(row['raw_cell'],context),status='pending',reasons=['unknown_teacher'],
                  parser_output=proposed([row]),decision=dict(lessons=proposed([row])))
        result,items=self.run_attach([row],[item])
        self.assertEqual(result[0]['review_status'],'needs_review')
        self.assertEqual(items[0]['reasons'],['unknown_teacher'])
        self.assertEqual(items[0]['decision']['lessons'][0]['subject'],self.target)
        self.assertEqual(items[0]['parser_output'][0]['subject'],self.source)
        self.assertEqual(result[0]['parse_source'],'extraction_ml_proposal')
        self.assertEqual(result[0]['automatic_review_rule'],'older_rule;'+POLICY)
        self.assertEqual(json.loads(result[0]['prior_confirmation_ids']),[5,73])

    def test_multiple_segments_and_idempotence(self):
        rows=[dict(self.row,subgroup=1),dict(self.row,subgroup=2)]
        result,items=self.run_attach(rows)
        self.assertEqual([r['subject'] for r in result],[self.target]*2)
        again,items=self.run_attach(result,items)
        self.assertEqual(again,result)
        self.assertFalse(items)

    def test_confirmed_cell_is_not_changed(self):
        row=dict(self.row,review_status='confirmed')
        result,items=self.run_attach([row])
        self.assertEqual(result,[row])

    def test_auto_evidence_supports_later_explicit_csv_review(self):
        from subject_feedback import classify
        result,_=self.run_attach()
        feedback=classify([result[0]['subject_proposal']],proposed(result))
        self.assertEqual(feedback[0]['status'],'accepted_candidate')
        self.assertEqual(feedback[0]['original'],self.source)

    def test_existing_subject_only_queue_is_removed(self):
        row=dict(self.row,review_status='needs_review')
        context={k:str(row[k]) for k in CONTEXT_FIELDS}
        item=dict(id=item_id(row['raw_cell'],context),status='pending',reasons=['subject_suggestion'],
                  parser_output=proposed([row]),decision=dict(lessons=proposed([row])))
        result,items=self.run_attach([row],[item])
        self.assertEqual(result[0]['review_status'],'parsed')
        self.assertFalse(items)

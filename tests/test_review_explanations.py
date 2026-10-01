import csv
import io
import unittest
from review_explanations import attach, explain
from review_queue import item_id, CONTEXT_FIELDS
from schedule_csv import write_schedule


class ExplanationTests(unittest.TestCase):
    def test_final_reasons_shared_by_segments_and_csv_column(self):
        row=dict(raw_cell='raw',sheet_name='1',group='A',date='2026-09-22',lesson_number=1,
                 review_status='needs_review',subgroup=1)
        ident=item_id(row['raw_cell'],{k:str(row[k]) for k in CONTEXT_FIELDS})
        items=[dict(id=ident,reasons=['unknown_classroom'])]
        result=attach([row,dict(row,subgroup=2)],items)
        self.assertEqual(result[0]['review_reason'],result[1]['review_reason'])
        self.assertIn('Кабинет',result[0]['review_reason'])
        stream=io.StringIO(newline=''); write_schedule(stream,result)
        loaded=list(csv.DictReader(io.StringIO(stream.getvalue())))
        self.assertEqual(loaded[0]['review_reason'],result[0]['review_reason'])
        self.assertNotIn('review_reason',row)
        self.assertEqual(attach([dict(row,review_status='parsed')],items)[0]['review_reason'],'')

    def test_proposals_and_unknown_reason_are_not_hidden(self):
        text=explain(dict(reasons=['new_diagnostic'],prior_confirmation_proposal={'lessons':[]},
                          teacher_suggestion={'status':'ambiguous'}))
        self.assertIn('new_diagnostic',text)
        self.assertIn('прежнего подтверждения',text)
        self.assertIn('Нет однозначного',text)

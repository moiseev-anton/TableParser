import copy
import unittest
from types import SimpleNamespace
from classroom_proposals import choose, prefill, visual_key
from dto import ClassroomDTO
from review_queue import item_id


class ClassroomProposalsTests(unittest.TestCase):
    def test_visual_letters_work_in_both_directions_and_multiple_positions(self):
        for source,target in [('2C','2С'),('AБC','АБС'),('С2','C2'),('cклад','склад')]:
            self.assertEqual(choose(source,[ClassroomDTO(1,target)])['status'],'proposal')
        self.assertEqual(visual_key('UX/UI'),'UХ/UI')  # Comparison key only, never display text.

    def test_exact_ambiguous_and_unrelated_values(self):
        rooms=[ClassroomDTO(1,'АC'),ClassroomDTO(2,'AС')]
        self.assertEqual(choose('АC',rooms)['status'],'unchanged')
        self.assertEqual(choose('AC',rooms)['status'],'ambiguous')
        for raw in ('14097','0','2c','Ж2'):
            self.assertEqual(choose(raw,[ClassroomDTO(1,'2С')])['status'],'unknown')

    def test_proposal_keeps_raw_subject_and_original_parser(self):
        context=dict(sheet_name='1',group='A',date='2026-09-16',lesson_number='1')
        row=dict(context,raw_cell='UX/UI Иванов (2C)',subject='UX/UI',teacher='Иванов',
                 classroom='2C',part=0,subgroup=0,review_status='needs_review')
        item=dict(id=item_id(row['raw_cell'],context),status='pending',reasons=['unknown_classroom'],
                  parser_output=[copy.deepcopy(row)],decision=dict(lessons=[copy.deepcopy(row)]))
        ctx=SimpleNamespace(classroom_service=SimpleNamespace(repo=SimpleNamespace(items=[ClassroomDTO(1,'2С')])))
        result=prefill([row],[item],ctx)[0]
        self.assertEqual(result['classroom'],'2С')
        self.assertEqual(result['subject'],'UX/UI')
        self.assertEqual(result['raw_cell'],row['raw_cell'])
        self.assertEqual(result['review_status'],'needs_review')
        self.assertEqual(item['parser_output'][0]['classroom'],'2C')
        self.assertEqual(item['decision']['lessons'][0]['classroom'],'2С')
        for status in ('confirmed','parsed'):
            self.assertEqual(prefill([dict(row,review_status=status)],[item],ctx)[0]['classroom'],'2C')
        item['reasons']=['conflicting_confirmations']
        self.assertEqual(prefill([row],[item],ctx)[0]['classroom'],'2C')

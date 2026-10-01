import json
import tempfile
import unittest
from pathlib import Path
from parse_summary import summarize


class SummaryTests(unittest.TestCase):
    def test_cells_not_subgroups_and_review_proposals_not_auto(self):
        base=dict(raw_cell='raw',sheet_name='1',group='A',date='2026-09-22',lesson_number=1,
                  subject='Опечатка',teacher='Иванов',part=0,subgroup=1)
        rows=[base,dict(base,subgroup=2)]
        fixed=[dict(r,subject='Правильно',review_status='parsed') for r in rows]
        with tempfile.TemporaryDirectory() as d:
            result=summarize(rows,fixed,[],Path(d))
            self.assertEqual((result['cells'],result['lessons'],result['automatic_corrections']),(1,2,1))
            fixed[1]['review_status']='needs_review'
            result=summarize(rows,fixed,[],Path(d))
            self.assertEqual((result['automatic_corrections'],result['needs_review']),(0,1))

    def test_repeat_ignores_date_not_group_and_malformed_history_visible(self):
        context=dict(sheet_name='1',group='A',date='2026-09-22',lesson_number=1)
        item=dict(id='a',raw_cell='raw',context=context,reasons=['unknown_teacher'])
        row=dict(context,raw_cell='raw',review_status='needs_review')
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); (root/'old').mkdir()
            path=root/'old'/'a.json'
            path.write_text(json.dumps(dict(item,context=dict(context,date='2026-09-01'))),encoding='utf-8')
            self.assertEqual(summarize([row],[row],[item],root)['repeated_review'],1)
            item['context']=dict(context,group='B')
            self.assertEqual(summarize([row],[row],[item],root)['repeated_review'],0)
            path.write_text('broken',encoding='utf-8')
            self.assertIsNone(summarize([row],[row],[item],root)['repeated_review'])

    def test_diagnostics_only_change_is_not_entity_correction(self):
        row=dict(raw_cell='raw',sheet_name='1',group='A',date='2026-09-22',lesson_number=1,
                 subject='Предмет',diagnostics=['warning'])
        with tempfile.TemporaryDirectory() as d:
            result=summarize([row],[dict(row,diagnostics=[])],[],Path(d))
            self.assertEqual(result['automatic_corrections'],0)

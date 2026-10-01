import unittest
from tools.audits.confirmed_parser_fields import compare


class ConfirmedFieldsTests(unittest.TestCase):
    def test_value_correction_is_not_labelled_extraction_error(self):
        row=dict(subject='Физика',teacher='Иванов',classroom=None,part=0,subgroup=0,annotations=[])
        result=compare('Физика Иванов',[row],[dict(row,teacher='Иванов И.И.')])
        self.assertEqual(result['category'],'canonical_value_difference_candidate')
        self.assertEqual(compare('Физика Иванов',[dict(row,teacher=None)],[row])['category'],'boundary_or_value_requires_review')

    def test_structure_annotations_and_diagnostics_are_distinct(self):
        row=dict(subject='Физика',teacher=None,classroom=None,part=0,subgroup=0,annotations=[])
        self.assertEqual(compare('Физика',[row],[dict(row,part=1)])['category'],'structure_requires_review')
        self.assertEqual(compare('Физика',[row],[dict(row,annotations=[{'kind':'exam'}])])['category'],'annotation_requires_review')
        self.assertEqual(compare('Физика',[row],[dict(row,diagnostics=['old'])])['category'],'same_values')
        parts=[dict(row,part=1),dict(row,part=2)]
        self.assertEqual(compare('Физика',parts,list(reversed(parts)))['category'],'same_values')

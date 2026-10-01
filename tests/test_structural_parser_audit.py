import unittest
from tools.audits.structural_parser_audit import structure, values


class StructuralAuditTests(unittest.TestCase):
    def test_row_order_does_not_change_structure(self):
        rows=[dict(part=1,subgroup=0,subject='A',teacher='X'),
              dict(part=2,subgroup=1,subject='B',teacher='Y')]
        self.assertEqual(structure(rows),structure(rows[::-1]))
        self.assertEqual(values(rows),values(rows[::-1]))

    def test_equal_slots_do_not_hide_swapped_teachers(self):
        rows=[dict(part=1,subgroup=0,subject='A',teacher='X'),
              dict(part=2,subgroup=0,subject='B',teacher='Y')]
        changed=[dict(rows[0],teacher='Y'),dict(rows[1],teacher='X')]
        self.assertEqual(structure(rows),structure(changed))
        self.assertNotEqual(values(rows),values(changed))

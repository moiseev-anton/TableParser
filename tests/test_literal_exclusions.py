import unittest
from tools.audits.literal_exclusions import difference_kind


class ExclusionTests(unittest.TestCase):
    def test_formatting_does_not_include_wrong_initials_or_alphabet(self):
        self.assertEqual(difference_kind('Усков М. А.','Усков М.А.'),'formatting_only')
        self.assertEqual(difference_kind('Борисов В.А','Борисов В.А.'),'formatting_only')
        self.assertEqual(difference_kind('Гончаров В.В.','Гончаров Д.В.'),'value_correction')
        self.assertEqual(difference_kind('2C','2С'),'value_correction')

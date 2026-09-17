import unittest
from evaluate_historical_extraction import values


class HistoricalMetricsTests(unittest.TestCase):
    def test_order_is_ignored_but_structure_and_duplicate_lessons_are_not(self):
        a=dict(subject='Физика',teacher='Иванов',part=1,subgroup=0)
        b=dict(subject='История',teacher='Петров',part=2,subgroup=0)
        self.assertEqual(values([a,b]),values([b,a]))
        self.assertNotEqual(values([a]),values([a,a]))
        self.assertNotEqual(values([a]),values([dict(a,part=0,subgroup=1)]))

    def test_annotation_kind_is_compared(self):
        row=dict(subject='Физика',annotations=[dict(kind='consultation',text='Консультация')])
        self.assertEqual(values([row]),values([dict(subject='Физика')],[['consultation']]))
        self.assertNotEqual(values([row]),values([dict(subject='Физика')],[[]]))

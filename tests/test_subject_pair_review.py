import unittest
from subject_pair_review import select


class SubjectPairSelectionTests(unittest.TestCase):
    def test_symmetric_pairs_appear_once_and_labels_are_not_inferred(self):
        rows=[dict(query='A',candidates=[dict(subject='B',basis='visual_key')]),
              dict(query='B',candidates=[dict(subject='A',basis='visual_key')])]
        result=select(rows)
        self.assertEqual(len(result),1)
        self.assertNotIn('decision',result[0])
        self.assertEqual(result,select(list(reversed(rows))))

    def test_each_candidate_type_has_a_separate_quota(self):
        rows=[dict(query='A',candidates=[dict(subject=str(i),basis=b) for i in range(10)])
              for b in ['visual_key']]
        self.assertEqual(len(select(rows,per_type=3)),3)

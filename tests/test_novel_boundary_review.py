from unittest.mock import patch
import unittest

from tools.audits.prepare_novel_boundary_review import collect_raw, representatives


class NovelBoundaryReviewTests(unittest.TestCase):
    def test_collect_exposure_from_nested_manifest_and_protocol(self):
        value = {'known_raw': ['old'], 'rows': [{'raw_cell': 'trained'}], 'note': 'not a raw'}
        self.assertEqual(set(collect_raw(value)), {'old', 'trained'})


    def test_transitive_duplicates_stay_in_one_component(self):
        edges = {frozenset(('a', 'b')), frozenset(('b', 'c'))}
        with patch('tools.audits.prepare_novel_boundary_review.close_to',
                   side_effect=lambda raw, refs: frozenset((raw, refs[0])) in edges):
            self.assertEqual(representatives(['d', 'c', 'b', 'a']), [['a', 'b', 'c'], ['d']])

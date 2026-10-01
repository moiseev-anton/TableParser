import unittest
from unittest.mock import patch

from prepare_verified_pairs import grouped_roles, partial_labels


class VerifiedPairTests(unittest.TestCase):
    def test_unreviewed_tokens_are_unknown_not_negative(self):
        raw = 'Математика Огурцова (3407)'
        row = dict(raw_cell=raw, start=11, end=19, literal='Огурцова', boundary_status='human_verified')
        parts, labels = partial_labels(row)
        self.assertEqual([p['text'] for p,l in zip(parts,labels) if l], ['Огурцова'])
        self.assertNotIn('O', labels)
        self.assertEqual(labels[0], None)
        row['literal'] = 'Огурцова А.Г.'
        with self.assertRaises(ValueError):
            partial_labels(row)

    def test_near_groups_inherit_evaluation_exclusion_transitively(self):
        rows = [dict(id=x,raw_cell=x) for x in ('a','b','c','d')]
        refs = [dict(id='test',raw_cell='eval',source='heldout',role='evaluation')]
        edges = {frozenset(e) for e in [('a','b'),('b','c'),('c','eval')]}
        with patch('prepare_verified_pairs.close_text',side_effect=lambda a,b: frozenset((a,b)) in edges):
            result = grouped_roles(rows, refs)
        self.assertEqual([r['split'] for r in result], ['development_only']*3+['training_candidate'])
        self.assertEqual(len({r['group_id'] for r in result[:3]}), 1)

    def test_training_repeat_is_not_an_independent_test(self):
        rows = [dict(id='a',raw_cell='Математика Огурцова')]
        refs = [dict(id='old',raw_cell=rows[0]['raw_cell'],source='train',role='training')]
        result = grouped_roles(rows, refs)[0]
        self.assertEqual(result['split'],'training_candidate')
        self.assertEqual(result['reference_matches'][0]['id'],'old')

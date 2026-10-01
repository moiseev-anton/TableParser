import unittest
from evaluate_subject_candidates import evaluate
from subject_candidates import SubjectIndex


class EvaluationTests(unittest.TestCase):
    def test_known_typo_is_not_mistaken_for_successful_correction(self):
        index=SubjectIndex({'Основы филасофии':{},'Основы философии':{}},{})
        pair=dict(id='x',left='Основы филасофии',right='Основы философии',decision=dict(
            relation='same',preferred_subject='Основы философии',canonical_status='confirmed'))
        results,summary=evaluate(index,[pair])
        self.assertEqual(summary['normal']['target_missing'],1)
        self.assertEqual(summary['discovery']['target_found'],1)

    def test_negative_pair_and_extraction_error_are_separate(self):
        index=SubjectIndex({'ПП.01 Практика':{},'ПП.02 Практика':{}},{})
        pair=dict(id='x',left='ПП.01 Практика',right='ПП.02 Практика',decision=dict(relation='different'))
        excluded=dict(pair,id='y',decision=dict(label_type='extraction_error'))
        _,summary=evaluate(index,[pair,excluded])
        self.assertEqual(summary['discovery']['different_subject_filtered'],2)
        self.assertEqual(summary['excluded']['excluded_extraction_error'],1)

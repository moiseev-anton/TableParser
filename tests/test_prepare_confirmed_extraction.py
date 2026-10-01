import unittest
from prepare_confirmed_extraction import classify, semantic_output, align_confirmed, review_category


class PreparationTests(unittest.TestCase):
    def test_only_diagnostics_are_ignored(self):
        a=[dict(subject='Математика',teacher='Иванов',diagnostics=[])]
        b=[dict(a[0],diagnostics=['warning'])]
        self.assertEqual(semantic_output(a),semantic_output(b))
        self.assertNotEqual(semantic_output(a),semantic_output([dict(b[0],teacher='Петров')]))

    def test_exact_text_wins_over_contained_alias(self):
        raw='РОВ / Классный час'
        spans,issues=align_confirmed(raw,[dict(subject=raw)],{'subjects':{'Классный час':raw}})
        self.assertEqual(issues,[])
        self.assertEqual(spans[0]['text'],raw)

    def test_missing_initials_are_not_invented(self):
        lessons=[dict(subject='Математика',teacher='Огурцова А.Г.')]
        spans,issues=align_confirmed('Математика Огурцова',lessons,{})
        self.assertEqual([s['field'] for s in spans],['subject'])
        self.assertEqual(review_category(lessons,issues),'literal_value_differs_from_confirmed')
        self.assertEqual(review_category(lessons*2,issues),'structure_requires_separate_schema')

    def test_normalized_and_near_repeats_are_not_new_test_data(self):
        known={'математика иванов и.и. (1207)'}
        self.assertEqual(classify('Математика  Иванов И.И. (1207)',[],known),'seen_training_or_evaluation')
        self.assertEqual(classify('Математика Иванов И.И. (1208)',[],known),'near_known_development')
        self.assertEqual(classify('История России Петров П.П.',[],known),'not_matched_requires_review')

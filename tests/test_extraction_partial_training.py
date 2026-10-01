import copy
import unittest

from extraction_ml import tokens
from extraction_partial_training import build_samples, fit_heads


def partial():
    raw='История Иванов'
    return dict(id='p',raw_cell=raw,tokens=tokens(raw),supervised_field='teacher',
                partial_bio_labels=[None,'B'],verified_span=dict(field='teacher',start=8,end=14,text='Иванов'),
                boundary_status='human_verified',group_id='g',split='training_candidate',
                identification_target='Иванов И.И.')


class PartialTrainingTests(unittest.TestCase):
    def test_masks_unknown_and_other_heads(self):
        row=partial()
        result, counts=build_samples([], [row])
        self.assertEqual(result['teacher']['y'],['B'])
        self.assertEqual(result['subject']['y'],[])
        self.assertEqual(result['classroom']['y'],[])
        self.assertEqual(counts['masked_unknown_tokens'],1)
        other=copy.deepcopy(row)
        other['identification_target']='НЕ ДОЛЖНО БЫТЬ ПРИЗНАКОМ'
        self.assertEqual(result,build_samples([], [other])[0])

    def test_dev_and_duplicate_weak_labels_excluded(self):
        row=partial()
        row['split']='development_only'
        result, counts=build_samples([dict(id='old',raw_cell=row['raw_cell'],spans=[])],[row])
        self.assertEqual(result['teacher']['y'],[])
        self.assertEqual(counts['excluded_full_duplicate_of_partial'],1)

    def test_rejects_false_negatives_and_split_crossing(self):
        row=partial()
        row['partial_bio_labels'][0]='O'
        with self.assertRaises(ValueError):
            build_samples([], [row])
        row=partial()
        other=dict(row,id='q',split='development_only')
        with self.assertRaises(ValueError):
            build_samples([], [row,other])

    def test_old_near_duplicate_cannot_bypass_development_exclusion(self):
        row=partial()
        row['split']='development_only'
        result,counts=build_samples([dict(id='old',raw_cell='История Иванова',spans=[])],[row])
        self.assertEqual(counts['excluded_full_near_development'],1)
        self.assertEqual(result['teacher']['y'],[])

    def test_real_fit_uses_full_background_and_partial_positive(self):
        from sklearn.feature_extraction import DictVectorizer
        raw='Физика Петров'
        full=dict(id='f',raw_cell=raw,spans=[dict(field='subject',start=0,end=6,text='Физика'),
                                          dict(field='teacher',start=7,end=13,text='Петров')])
        samples,_=build_samples([full],[partial()],fields=('teacher',))
        vectorizer=DictVectorizer().fit(samples['teacher']['x'])
        heads=fit_heads(samples,vectorizer)
        self.assertEqual(set(heads['teacher'].classes_),{'B','O'})
        with self.assertRaises(ValueError):
            fit_heads(build_samples([], [partial()],fields=('teacher',))[0],vectorizer)

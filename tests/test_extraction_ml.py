import unittest

from extraction_ml import (FIELDS, bio_labels, choose_training, decode, features,
                           normalized_spans, span_metrics, tokens)


class ExtractionMLTests(unittest.TestCase):
    def test_tokenizer_preserves_unicode_offsets_and_case(self):
        raw = 'Физика иванов И.И. (1207'
        parts = tokens(raw)
        self.assertEqual([t['text'] for t in parts][-2:], ['(', '1207'])
        self.assertTrue(all(raw[t['start']:t['end']] == t['text'] for t in parts))
        lower = next(i for i, t in enumerate(parts) if t['text'] == 'иванов')
        values = features(raw, parts)[lower]
        self.assertEqual(values['0:word'], 'иванов')
        self.assertEqual(values['0:shape'], 'xxxxxx')

    def test_nested_annotation_and_part_round_trip_without_flattening(self):
        raw = 'Физика (СР 1ч)'
        spans = [dict(field='subject', start=0, end=6, text='Физика'),
                 dict(field='annotation', start=7, end=14, text='(СР 1ч)'),
                 dict(field='part', start=7, end=14, text='(СР 1ч)')]
        parts, labels = bio_labels(raw, spans)
        actual = decode(raw, parts, labels)
        self.assertEqual({(s['field'],s['start'],s['end']) for s in actual},
                         {(s['field'],s['start'],s['end']) for s in spans})

    def test_incomplete_weak_labels_are_not_training_truth(self):
        with self.assertRaisesRegex(ValueError, 'Incomplete'):
            bio_labels('Физика Иванов', [dict(field='subject', start=0, end=6, text='Физика')])

    def test_partial_token_boundary_is_not_silently_shifted(self):
        with self.assertRaisesRegex(ValueError, 'incompatible'):
            bio_labels('Физика', [dict(field='subject', start=0, end=5, text='Физик')])

    def test_decoder_does_not_join_across_outside_token(self):
        raw = 'Иванов / Петров'
        parts = tokens(raw)
        labels = {field:['O']*len(parts) for field in FIELDS}
        labels['teacher'] = ['I','O','I']
        self.assertEqual([s['text'] for s in decode(raw,parts,labels)], ['Иванов','Петров'])

    def test_training_excludes_heldout_text_and_near_duplicates(self):
        def example(raw, split='train'):
            return dict(raw_cell=raw, split=split, weak_training_candidate=True,
                        spans=[dict(field='subject', start=0, end=len(raw), text=raw)])
        heldout = 'Математика Иванов И.И. (1207)'
        pool = [example(heldout), example('Математика Иванов И.И. (1208)'),
                example('История'), example('История', 'test')]
        accepted, excluded = choose_training(pool,[heldout])
        self.assertEqual([r['raw_cell'] for r in accepted], ['История'])
        self.assertEqual(excluded['close_to_heldout_raw'], 2)

    def test_metrics_require_exact_field_and_boundaries(self):
        row = {'expected_spans':[dict(field='teacher',start=0,end=6)],
               'predicted_spans':[dict(field='teacher',start=0,end=5)]}
        metrics = span_metrics([row])
        self.assertEqual(metrics['exact_cells'], 0)
        self.assertEqual(metrics['fields']['teacher']['fp'], 1)
        self.assertEqual(metrics['fields']['teacher']['fn'], 1)
        self.assertIsNone(metrics['fields']['subgroup']['f1'])

    def test_review_annotation_target_is_mapped_to_its_field(self):
        span = dict(target='annotation:0',start=0,end=4,text='(СР)')
        self.assertEqual(normalized_spans('(СР)',[span])[0]['field'],'annotation')


if __name__ == '__main__':
    unittest.main()

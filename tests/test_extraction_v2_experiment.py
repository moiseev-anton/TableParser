import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from extraction_review import save_json
from extraction_v2_experiment import digest, score


class ReservedScoreTests(unittest.TestCase):
    def test_score_requires_review_and_checks_frozen_predictions(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/'model.joblib').write_bytes(b'test artifact; scorer does not load it')
            prediction=dict(id='reserved',raw_cell='Физика',predicted_spans=[dict(field='subject',start=0,end=6,text='Физика')])
            save_json(root/'reserved_predictions.json',[prediction])
            save_json(root/'summary.json',dict(model_sha256=digest(root/'model.joblib'),reserved_predictions_sha256=digest(root/'reserved_predictions.json')))
            labels=root/'labels.jsonl'
            labels.write_text('',encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'explicit reviewed'):
                score(root,labels)
            import json
            label=dict(id='reserved',raw_cell='Физика',label_status='confirmed_boundaries',
                       decision=dict(complete=True,spans=[dict(target='subject',start=0,end=6,text='Физика')]))
            labels.write_text(json.dumps(label)+'\n',encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()):
                score(root,labels)
            self.assertEqual(len(list(root.glob('reserved_score_*.json'))),1)
            save_json(root/'reserved_predictions.json',[])
            with self.assertRaisesRegex(ValueError,'Frozen'):
                score(root,labels)


if __name__ == '__main__':
    unittest.main()

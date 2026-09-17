"""Update only note/hour classifiers using a previously prepared, filtered dataset."""

import argparse
import warnings
from pathlib import Path

from extraction_ml import bio_labels, features
from extraction_review import read_json, save_json
from extraction_v2 import predict_joint
from prospective_extraction import digest


def train(previous, prepared, output):
    import joblib
    from sklearn.linear_model import LogisticRegression
    from sklearn.exceptions import ConvergenceWarning
    if output.exists():
        raise ValueError('Output already exists')
    paths = [previous/'model.joblib', previous/'predictions.json', prepared/'training_manifest.json',
        prepared/'summary.json', Path(__file__), Path('extraction_ml.py'), Path('extraction_v2.py'),
        Path('lesson_annotations.py')]
    hashes = {str(p.resolve()): digest(p) for p in paths}
    model = joblib.load(previous/'model.joblib')
    rows = read_json(prepared/'training_manifest.json')
    x, y = [], {'annotation': [], 'part': []}
    for row in rows:
        tokens, labels = bio_labels(row['raw_cell'], row['spans'])
        x.extend(features(row['raw_cell'], tokens))
        for field in y:
            y[field].extend(labels[field])
    matrix = model['vectorizer'].transform(x)
    convergence = []
    for field in y:
        head = LogisticRegression(C=1., class_weight='balanced', max_iter=500, random_state=42)
        with warnings.catch_warnings(record=True) as captured:
            warnings.simplefilter('always', ConvergenceWarning)
            head.fit(matrix, y[field])
        convergence.extend(str(w.message) for w in captured if issubclass(w.category, ConvergenceWarning))
        model['heads'][field] = head
        print('Trained ' + field, flush=True)
    diagnostic = [dict(r, predicted_spans=predict_joint(r['raw_cell'], model['vectorizer'], model['heads']))
                  for r in read_json(previous/'predictions.json')]
    for name, expected in hashes.items():
        if digest(Path(name)) != expected:
            raise ValueError('Input changed: ' + name)
    output.mkdir(parents=True, exist_ok=False)
    joblib.dump(model, output/'model.joblib', compress=3)
    save_json(output/'training_manifest.json', rows)
    save_json(output/'predictions.json', diagnostic)
    summary = read_json(prepared/'summary.json')
    save_json(output/'summary.json', dict(summary, input_sha256=hashes,
        convergence_warnings=convergence, updated_heads=list(y),
        preserved_heads=['subject', 'teacher', 'classroom', 'subgroup'],
        vectorizer='unchanged_from_previous', automatic_application=False,
        preparation_input_sha256=summary['input_sha256']))
    (output/'training_code.py').write_text(Path(__file__).read_text(encoding='utf-8'), encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('previous', 'prepared', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    args = parser.parse_args()
    train(args.previous, args.prepared, args.output)

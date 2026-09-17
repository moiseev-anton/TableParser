"""Train a separate marker candidate with frozen controls excluded; never activate."""

import argparse
import hashlib
import warnings
from collections import Counter
from pathlib import Path

from extraction_marker_training import POLICY, repair, variants
from extraction_ml import FIELDS, bio_labels, features
from extraction_review import read_json, save_json
from prospective_extraction import digest
from extraction_v2 import predict_joint
from structural_review import close_to


def train(previous, graphs, output):
    import joblib
    from sklearn.feature_extraction import DictVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.exceptions import ConvergenceWarning
    if output.exists():
        raise ValueError('Output already exists')
    root = Path(__file__).resolve().parent
    paths = [previous/'training_manifest.json', previous/'summary.json', previous/'model.joblib',
             previous/'predictions.json', graphs, Path(__file__), root/'extraction_marker_training.py',
             root/'extraction_ml.py', root/'extraction_v2.py', root/'lesson_annotations.py',
             root/'structural_review.py', root/'prospective_extraction.py']
    rows = read_json(paths[0])
    held = set(read_json(previous/'summary.json')['excluded_control_raw'])
    for row in read_json(graphs):
        held.add(row['raw_cell'])
        held.update(s['text'] for s in row['graph']['segments'])
    # All prepared blind and daily packs stay out, including unreviewed strings.
    for directory in ('prospective_names_v3_05', 'daily_changes'):
        for path in sorted((root/'data/extraction_ml'/directory).rglob('unlabelled.json')):
            paths.append(path)
            held.update(row['raw_cell'] for row in read_json(path))
    hashes = {str(p.resolve()): digest(p) for p in paths}
    held = sorted(held)
    training, seen, counts = [], set(), Counter()
    for index, row in enumerate(rows):
        candidates = [repair(row)]
        if int(hashlib.sha256(row['id'].encode()).hexdigest()[:8], 16) % 10 == 0:
            candidates += variants(row)
        for candidate in candidates:
            raw = candidate['raw_cell']
            if raw in seen:
                counts['duplicate'] += 1
                continue
            if close_to(raw, held):
                counts['close_to_control'] += 1
                continue
            seen.add(raw)
            training.append(candidate)
            counts[candidate['augmentation']] += 1
        if index % 3000 == 0:
            print(f'Filtered {index}/{len(rows)}', flush=True)
    x, y = [], {f: [] for f in FIELDS}
    for row in training:
        tokens, labels = bio_labels(row['raw_cell'], row['spans'])
        x.extend(features(row['raw_cell'], tokens))
        for field in FIELDS:
            y[field].extend(labels[field])
    print(f'Training {len(training)} variants, {len(x)} tokens', flush=True)
    vectorizer = DictVectorizer()
    matrix = vectorizer.fit_transform(x)
    heads, convergence = {}, []
    for field in FIELDS:
        if len(set(y[field])) == 1:
            heads[field] = y[field][0]
        else:
            head = LogisticRegression(C=1., class_weight='balanced', max_iter=500, random_state=42)
            with warnings.catch_warnings(record=True) as captured:
                warnings.simplefilter('always', ConvergenceWarning)
                head.fit(matrix, y[field])
            convergence.extend(str(w.message) for w in captured if issubclass(w.category, ConvergenceWarning))
            heads[field] = head
        print('Trained ' + field, flush=True)
    for name, expected in hashes.items():
        if digest(Path(name)) != expected:
            raise ValueError('Training input changed: ' + name)
    output.mkdir(parents=True, exist_ok=False)
    joblib.dump(dict(schema_version=3, vectorizer=vectorizer, heads=heads, fields=FIELDS),
                output/'model.joblib', compress=3)
    save_json(output/'training_manifest.json', training)
    # Keep old expectations untouched, but store actual candidate predictions.
    diagnostic = [dict(r, predicted_spans=predict_joint(r['raw_cell'], vectorizer, heads))
                  for r in read_json(previous/'predictions.json')]
    save_json(output/'predictions.json', diagnostic)
    (output/'training_code.py').write_text(Path(__file__).read_text(encoding='utf-8'), encoding='utf-8')
    save_json(output/'summary.json', dict(training_variants=len(training), tokens=len(x),
        augmentations=dict(counts), convergence_warnings=convergence, label_policy=POLICY,
        excluded_control_raw=held, input_sha256=hashes,
        limitations=['Weak and synthetic labels; known development evaluation only.',
                     'Original diagnostic expectations are preserved, not silently relabelled.',
                     'No independent accuracy claim, identity mapping or production activation.']))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('previous', 'graphs', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    train(args.previous, args.graphs, args.output)

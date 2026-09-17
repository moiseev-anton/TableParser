"""New offline extraction weights for incomplete names; no activation or identity mapping."""

import argparse
import hashlib
import json
import warnings
from collections import Counter
from pathlib import Path

from extraction_ml import FIELDS, bio_labels, features, span_metrics
from extraction_name_training import name_variants, bare_name_variants, negative_name_variants, vacancy_variant
from extraction_review import read_json, save_json
from extraction_v2 import predict_joint
from structural_review import close_to


def train(previous, structural_pack, output):
    import joblib
    from sklearn.feature_extraction import DictVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.exceptions import ConvergenceWarning
    root = Path(__file__).resolve().parent
    old_rows = read_json(previous / 'training_manifest.json')
    diagnostic = read_json(previous / 'predictions.json')
    reserved_score = sorted(previous.glob('reserved_score_*.json'))[-1]
    diagnostic += [dict(r, kind='previously_reviewed_reserved') for r in read_json(reserved_score)['cases']]
    probe_path=root/'tests/fixtures/extraction_name_challenges.json'
    for index, probe in enumerate(read_json(probe_path)):
        spans=[]
        for field in ('subject','teacher'):
            value=probe[field]
            if value:
                start=probe['raw_cell'].index(value)
                spans.append(dict(field=field,start=start,end=start+len(value),text=value))
        diagnostic.append(dict(id='name_probe:'+str(index),kind='synthetic_name_development',
                               raw_cell=probe['raw_cell'],expected_spans=spans))
    held = [r['raw_cell'] for r in diagnostic]
    held += read_json(structural_pack / 'manifest.json')['excluded_from_future_training_raw']
    held += [r['raw_cell'] for r in read_json(root/'tests/fixtures/reported_lesson_cases.json')]
    shadow_path = root/'data/extraction_ml/shadow_02/comparison.json'
    held += [r['raw_cell'] for r in read_json(shadow_path)['remaining_unique_raw']]
    training, seen, counts = [], set(), Counter()
    for row in old_rows:
        # Keep the previous balance and add new corruptions only to original sources.
        # Sparse placeholder examples teach the marker without overwhelming short names.
        placeholder = vacancy_variant(row) if int(hashlib.sha256(row['id'].encode()).hexdigest()[:8],16) % 12 == 0 else []
        variants = [row] + (name_variants(row) + bare_name_variants(row) + negative_name_variants(row) + placeholder
                            if row['augmentation'] == 'original' else [])
        for variant in variants:
            raw = variant['raw_cell']
            if raw in seen:
                counts['excluded_duplicate'] += 1
                continue
            if close_to(raw, held):
                counts['excluded_close_to_control'] += 1
                continue
            seen.add(raw)
            training.append(variant)
            counts[variant['augmentation']] += 1
    x, y = [], {field: [] for field in FIELDS}
    for row in training:
        tokens, labels = bio_labels(row['raw_cell'], row['spans'])
        x.extend(features(row['raw_cell'], tokens))
        for field in FIELDS:
            y[field].extend(labels[field])
    print(f'Training {len(training)} variants / {len(x)} tokens', flush=True)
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
            convergence += [str(w.message) for w in captured if issubclass(w.category, ConvergenceWarning)]
            heads[field] = head
        print('Trained ' + field, flush=True)
    old_model = joblib.load(previous/'model.joblib')
    for row in diagnostic:
        row['before_spans'] = predict_joint(row['raw_cell'], old_model['vectorizer'], old_model['heads'])
        row['predicted_spans'] = predict_joint(row['raw_cell'], vectorizer, heads)
    output.mkdir(parents=True, exist_ok=False)
    joblib.dump(dict(schema_version=3, vectorizer=vectorizer, heads=heads, fields=FIELDS), output/'model.joblib', compress=3)
    save_json(output/'training_manifest.json', training)
    save_json(output/'predictions.json', diagnostic)
    paths = [previous/'training_manifest.json', previous/'model.joblib', previous/'predictions.json',
             reserved_score, structural_pack/'manifest.json', shadow_path, Path(__file__),
             root/'extraction_name_training.py', root/'extraction_v2.py', root/'extraction_ml.py',
             root/'teacher_names.py', root/'structural_review.py', root/'lesson_annotations.py',
             root/'tests/fixtures/reported_lesson_cases.json', probe_path]
    metrics = {kind: {name: span_metrics([r for r in diagnostic if r['kind']==kind], key)
                     for name,key in [('before','before_spans'),('after','predicted_spans')]}
               for kind in sorted({r['kind'] for r in diagnostic})}
    save_json(output/'summary.json', {'training_variants':len(training), 'tokens':len(x),
        'augmentations':dict(counts), 'convergence_warnings':convergence, 'metrics':metrics,
        'excluded_control_raw':held,
        'input_sha256':{str(p.resolve()):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths},
        'limitations':['Weak training labels and synthetic transformations; not independently verified examples.',
                      'Vacancy negative vocabulary intentionally derived from known development error; not a blind generalization test.',
                      'Known diagnostic and shadow cases, no blind accuracy estimate.',
                      'All existing and new variants filtered against controls at similarity 0.85.',
                      'No identity normalization, production activation, or automatic application.']})
    print(json.dumps({k:{method:v['exact_cells'] for method,v in m.items()} for k,m in metrics.items()}))


if __name__ == '__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    for name in ('previous','structural-pack','output'):
        cli.add_argument('--'+name,type=Path,required=True)
    args=cli.parse_args()
    train(args.previous,args.structural_pack,args.output)

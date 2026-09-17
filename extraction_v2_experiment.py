"""Train v2 offline, freeze new predictions, score reserved cases only after review."""

import argparse
import hashlib
import json
import warnings
from collections import Counter
from datetime import datetime
from pathlib import Path

from config.settings import settings
from extraction_ml import (FIELDS, bio_labels, choose_training, features, normalized_raw,
                           normalized_spans, predict, span_metrics)
from extraction_review import make_item, read_json, render, save_json, select_rows
from extraction_v2 import augment, is_close, marker_variants, predict_joint


def json_lines(path):
    return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines()]


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def reserve(dataset, previous_run, output, limit=12):
    rows = json_lines(dataset)
    exposed = []
    for path in (settings.DATA_DIR / 'extraction').glob('review_pilot_*/*.json'):
        row = read_json(path)
        if 'raw_cell' in row:
            exposed.append(row['raw_cell'])
    exposed += [r['raw_cell'] for r in read_json(settings.BASE_DIR / 'tests/fixtures/reported_lesson_cases.json')]
    exposed += [r['raw'] for r in read_json(settings.BASE_DIR / 'tests/fixtures/extraction_challenges.json')]
    prior_training = [r['raw_cell'] for r in read_json(previous_run / 'training_manifest.json')]
    pool = [row for row in rows if row['split'] == 'test' and row['weak_training_candidate']
            and not is_close(row['raw_cell'], exposed) and not is_close(row['raw_cell'], prior_training)]
    selected = select_rows(pool, limit)
    if len(selected) != limit:
        raise ValueError(f'Only {len(selected)} new eligible cases; requested {limit}')
    output.mkdir(parents=True, exist_ok=False)
    dataset_hash = digest(dataset)
    for row in selected:
        save_json(output / (row['id'] + '.json'), make_item(row, dataset, dataset_hash))
    save_json(output / 'manifest.json', {'dataset': str(dataset.resolve()), 'dataset_sha256': dataset_hash,
              'previous_model_sha256': digest(previous_run / 'model.joblib'),
              'raw_cells': [r['raw_cell'] for r in selected], 'ids': [r['id'] for r in selected],
              'selected_before_v2_training': True, 'eligible_pool': len(pool),
              'limitations': ['Text similarity <0.85 to prior training and discussed examples does not exclude every shared template.',
                              'Archive-proposed boundaries need explicit user review; not yet ground truth.']})
    render(output)
    print(f'Reserved {len(selected)} of {len(pool)} eligible cases: {output}', flush=True)


def train(args):
    import joblib
    import sklearn
    from sklearn.exceptions import ConvergenceWarning
    from sklearn.feature_extraction import DictVectorizer
    from sklearn.linear_model import LogisticRegression

    rows = json_lines(args.dataset)
    reviewed = json_lines(args.reviewed)
    if not reviewed or any(r.get('label_status') != 'confirmed_boundaries' or not r['decision'].get('complete') for r in reviewed):
        raise ValueError('Expected the previously reviewed diagnostic set')
    old_predictions = read_json(args.previous_run / 'predictions.json')
    reserved = read_json(args.reserved / 'manifest.json')
    if reserved['dataset_sha256'] != digest(args.dataset):
        raise ValueError('Dataset differs from the reserved split')
    if reserved['previous_model_sha256'] != digest(args.previous_run / 'model.joblib'):
        raise ValueError('Previous model changed since reservation')
    heldout_raw = [r['raw_cell'] for r in reviewed] + [r['raw_cell'] for r in old_predictions] + reserved['raw_cells']
    original, exclusions = choose_training(rows, heldout_raw)
    if not original:
        raise ValueError('No eligible original training rows')
    training, kinds, seen = [], Counter(), set()
    for index, row in enumerate(original):
        variants = [dict(row, augmentation='original')] + augment(row)
        if index % 30 == 0:
            variants.extend(marker_variants(row))
        for variant in variants:
            text = ' '.join(variant['raw_cell'].split())  # retain case-changing augmentation
            if text in seen:
                kinds['excluded_duplicate_variant'] += 1
                continue
            if variant['augmentation'] != 'original' and is_close(variant['raw_cell'], heldout_raw):
                kinds['excluded_variant_close_to_control'] += 1
                continue
            bio_labels(variant['raw_cell'], variant['spans'])
            seen.add(text)
            training.append(variant)
            kinds[variant['augmentation']] += 1
    x, y, span_counts = [], {field: [] for field in FIELDS}, Counter()
    for row in training:
        parts, labels = bio_labels(row['raw_cell'], row['spans'])
        x.extend(features(row['raw_cell'], parts))
        for field in FIELDS:
            y[field].extend(labels[field])
            span_counts[field] += labels[field].count('B')
    print(f'v2: {len(original)} original cells, {len(training)} total variants, {len(x)} tokens', flush=True)
    vectorizer = DictVectorizer()
    matrix = vectorizer.fit_transform(x)
    heads, convergence = {}, []
    for field in FIELDS:
        classes = sorted(set(y[field]))
        if len(classes) == 1:
            heads[field] = classes[0]
        else:
            head = LogisticRegression(C=1.0, class_weight='balanced', max_iter=500, random_state=42)
            with warnings.catch_warnings(record=True) as captured:
                warnings.simplefilter('always', ConvergenceWarning)
                head.fit(matrix, y[field])
            convergence.extend(f'{field}: {w.message}' for w in captured if issubclass(w.category, ConvergenceWarning))
            heads[field] = head
        print(f'{field}: {span_counts[field]} spans', flush=True)
    evaluation = []
    for old in old_predictions:
        raw = old['raw_cell']
        evaluation.append({'id': old['id'], 'kind': old['kind'], 'raw_cell': raw,
                           'expected_spans': old['expected_spans'], 'v1_spans': old['predicted_spans'],
                           'v2_independent_spans': predict(raw, vectorizer, heads),
                           'predicted_spans': predict_joint(raw, vectorizer, heads)})
    partitions = {kind: {method: span_metrics([r for r in evaluation if r['kind'] == kind], key)
                  for method, key in [('v1', 'v1_spans'), ('v2_independent', 'v2_independent_spans'), ('v2_joint', 'predicted_spans')]}
                  for kind in sorted({r['kind'] for r in evaluation})}
    output = args.output
    output.mkdir(parents=True, exist_ok=False)
    joblib.dump({'schema_version': 2, 'decoder': 'joint_viterbi_single_lesson', 'fields': FIELDS,
                 'vectorizer': vectorizer, 'heads': heads}, output / 'model.joblib', compress=3)
    # Freeze predictions before any new manual boundaries are submitted; no expected labels read here.
    reserved_predictions = [{'id': identity, 'raw_cell': raw, 'predicted_spans': predict_joint(raw, vectorizer, heads)}
                            for identity, raw in zip(reserved['ids'], reserved['raw_cells'])]
    save_json(output / 'reserved_predictions.json', reserved_predictions)
    summary = {'original_training_cells': len(original), 'training_variants': len(training),
               'training_tokens': len(x), 'feature_count': matrix.shape[1], 'training_spans': dict(span_counts),
               'augmentations': dict(kinds), 'original_exclusions': exclusions, 'metrics': partitions,
               'convergence_warnings': convergence, 'sklearn_version': sklearn.__version__,
               'reserved': reserved, 'model_sha256': digest(output / 'model.joblib'),
               'reserved_predictions_sha256': digest(output / 'reserved_predictions.json'),
               'inputs_and_code_sha256': {str(path.resolve()): digest(path) for path in
                   [args.dataset, args.reviewed, args.reserved / 'manifest.json', args.previous_run / 'model.joblib',
                    args.previous_run / 'predictions.json', Path(__file__), settings.BASE_DIR / 'extraction_v2.py',
                    settings.BASE_DIR / 'extraction_ml.py']},
               'limitations': ['Original training boundaries are weak labels; augmentation does not create independently verified data.',
                   'Previous 12 reviewed cases and six synthetic cases are diagnostics used during development.',
                   'Reserved cases are not scored until explicitly reviewed. Shared templates may remain despite similarity filtering.',
                   'Single-lesson decoder: one contiguous span per field except annotations; annotation/part nesting allowed.',
                   'Structural consistency does not guarantee correct fields. No identity normalization or multi-lesson relations.',
                   'No automatic application; no calibrated confidence or thresholds tuned on reserved cases.']}
    save_json(output / 'summary.json', summary)
    save_json(output / 'predictions.json', evaluation)
    save_json(output / 'training_manifest.json', [{'id': r['id'], 'parent_id': r.get('parent_id'),
               'augmentation': r['augmentation'], 'raw_cell': r['raw_cell'], 'spans': normalized_spans(r['raw_cell'], r['spans'])} for r in training])
    lines = ['# Вторая версия извлечения', '',
             'Результаты ниже — диагностика на уже обсуждавшихся случаях, не независимая точность.', '',
             '| Набор | V1: строки целиком | V2 без согласования | V2 с согласованием | Всего |', '|---|---:|---:|---:|---:|']
    for kind, values in partitions.items():
        lines.append(f"| {kind} | {values['v1']['exact_cells']} | {values['v2_independent']['exact_cells']} | {values['v2_joint']['exact_cells']} | {values['v1']['cells']} |")
    lines += ['', 'Новая подборка зарезервирована; её оценки появятся только после ручной проверки границ.', '']
    for row in evaluation:
        lines += [f"## {row['id']}", '', '```text', row['raw_cell'], '```', '']
        for field in FIELDS:
            expected = [s['text'] for s in row['expected_spans'] if s['field'] == field]
            predicted = [s['text'] for s in row['predicted_spans'] if s['field'] == field]
            if expected or predicted:
                lines.append(f'- {field}: ожидалось {json.dumps(expected,ensure_ascii=False)}; V2 {json.dumps(predicted,ensure_ascii=False)}')
        lines.append('')
    (output / 'README.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(json.dumps({'output': str(output), 'metrics': {kind: {m: v['exact_cells'] for m,v in values.items()} for kind,values in partitions.items()}}, ensure_ascii=False))


def score(run, labels_path):
    summary = read_json(run / 'summary.json')
    if digest(run / 'model.joblib') != summary['model_sha256'] or digest(run / 'reserved_predictions.json') != summary['reserved_predictions_sha256']:
        raise ValueError('Frozen model or predictions changed')
    predicted = read_json(run / 'reserved_predictions.json')
    labels = {r['id']: r for r in json_lines(labels_path)}
    results = []
    for row in predicted:
        label = labels.get(row['id'])
        if not label or label.get('label_status') != 'confirmed_boundaries' or not label['decision'].get('complete'):
            raise ValueError('All reserved examples need explicit reviewed boundaries')
        if label['raw_cell'] != row['raw_cell'] or label['decision'].get('ignored'):
            raise ValueError('Reserved text changed or masked scoring is needed')
        results.append(dict(row, expected_spans=normalized_spans(row['raw_cell'], label['decision']['spans'])))
    result = {'metrics': span_metrics(results), 'labels_sha256': digest(labels_path),
              'model_sha256': summary['model_sha256'], 'cases': results}
    path = run / ('reserved_score_' + datetime.now().strftime('%Y-%m-%d_%H-%M-%S-%f') + '.json')
    save_json(path, result)
    print(json.dumps({'output': str(path), 'metrics': result['metrics']}, ensure_ascii=False))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest='command', required=True)
    prepare = sub.add_parser('reserve')
    prepare.add_argument('--dataset', type=Path, required=True)
    prepare.add_argument('--previous-run', type=Path, required=True)
    prepare.add_argument('--output', type=Path, required=True)
    learner = sub.add_parser('train')
    for field in ('dataset', 'reviewed', 'previous-run', 'reserved', 'output'):
        learner.add_argument('--' + field, type=Path, required=True)
    scorer = sub.add_parser('score')
    scorer.add_argument('--run', type=Path, required=True)
    scorer.add_argument('--labels', type=Path, required=True)
    args = cli.parse_args()
    if args.command == 'reserve':
        reserve(args.dataset, args.previous_run, args.output)
    elif args.command == 'train':
        train(args)
    else:
        score(args.run, args.labels)


if __name__ == '__main__':
    main()

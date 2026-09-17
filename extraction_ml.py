"""Offline token classification experiment; never applies changes to schedules."""

import argparse
import hashlib
import json
import re
from collections import Counter
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path

from config.loader import load_yaml
from config.settings import settings
from extraction_dataset import align
from lesson_annotations import extract_annotations

FIELDS = ('subject', 'teacher', 'classroom', 'annotation', 'part', 'subgroup')
NEAR_DUPLICATE_RATIO = 0.85  # fixed before examining experiment results


def tokens(raw):
    return [{'text': m[0], 'start': m.start(), 'end': m.end()} for m in re.finditer(r'\w+|[^\w\s]', raw)]


def shape(text):
    return ''.join('X' if c.isupper() else 'x' if c.islower() else 'd' if c.isdigit() else c for c in text)


def features(raw, parts):
    result = []
    for index, token in enumerate(parts):
        row = {'bias': 1.0, 'start_of_cell': index == 0, 'end_of_cell': index == len(parts) - 1,
               'distance_from_end': min(len(parts) - index - 1, 12),
               'position_fraction': index / max(1, len(parts) - 1)}
        for offset in range(-2, 3):
            position = index + offset
            prefix = str(offset) + ':'
            if not 0 <= position < len(parts):
                row[prefix + 'boundary'] = True
                continue
            text = parts[position]['text']
            row.update({prefix + 'word': text.casefold(), prefix + 'shape': shape(text),
                        prefix + 'length': min(len(text), 20), prefix + 'is_digit': text.isdigit(),
                        prefix + 'prefix2': text[:2].casefold(), prefix + 'suffix3': text[-3:].casefold(),
                        prefix + 'is_single_letter': len(text) == 1 and text.isalpha()})
        if index:
            row['gap_before'] = bool(raw[parts[index-1]['end']:token['start']])
        result.append(row)
    return result


def span_key(span):
    return span.get('field', span.get('target', '')).split(':')[0], span['start'], span['end']


def normalized_spans(raw, spans):
    result = []
    for span in spans:
        field, start, end = span_key(span)
        if field not in FIELDS or type(start) is not int or type(end) is not int or not 0 <= start < end <= len(raw):
            raise ValueError('Invalid span')
        if raw[start:end] != span['text']:
            raise ValueError('Span text does not match raw')
        result.append(dict(field=field, start=start, end=end, text=raw[start:end]))
    return result


def bio_labels(raw, spans):
    parts = tokens(raw)
    labels = {field: ['O'] * len(parts) for field in FIELDS}
    for span in normalized_spans(raw, spans):
        positions = [i for i, token in enumerate(parts) if span['start'] <= token['start'] and token['end'] <= span['end']]
        if not positions or parts[positions[0]]['start'] != span['start'] or parts[positions[-1]]['end'] != span['end']:
            raise ValueError('Span boundary is incompatible with tokenizer')
        for number, position in enumerate(positions):
            if labels[span['field']][position] != 'O':
                raise ValueError('Overlapping spans in one field')
            labels[span['field']][position] = 'B' if number == 0 else 'I'
    covered = {i for span in spans for i in range(span['start'], span['end'])}
    if any(c.isalnum() and i not in covered for i, c in enumerate(raw)):
        raise ValueError('Incomplete weak labels: letters or digits outside all spans')
    return parts, labels


def decode(raw, parts, labels):
    spans = []
    for field in FIELDS:
        start, end = None, None
        for token, label in zip(parts, labels[field]):
            if label not in ('O', 'B', 'I'):
                raise ValueError('Invalid BIO label')
            if label in ('O', 'B') and start is not None:
                spans.append(dict(field=field, start=start, end=end, text=raw[start:end]))
                start, end = None, None
            if label != 'O':
                # An orphan I starts a span; do not join across an O token.
                if start is None:
                    start = token['start']
                end = token['end']
        if start is not None:
            spans.append(dict(field=field, start=start, end=end, text=raw[start:end]))
    return sorted(spans, key=lambda s: (s['start'], s['end'], s['field']))


def normalized_raw(raw):
    return ' '.join(raw.casefold().split())


def choose_training(rows, heldout_raw):
    heldout = [normalized_raw(raw) for raw in heldout_raw]
    training, excluded, seen = [], Counter(), set()
    for row in rows:
        if row['split'] != 'train' or not row['weak_training_candidate']:
            excluded['not_training_candidate'] += 1
            continue
        text = normalized_raw(row['raw_cell'])
        if text in seen:
            excluded['duplicate_normalized_raw'] += 1
            continue
        # Compare only text for split protection; held-out labels never become features.
        if any(SequenceMatcher(None, text, other, autojunk=False).ratio() >= NEAR_DUPLICATE_RATIO for other in heldout):
            excluded['close_to_heldout_raw'] += 1
            continue
        try:
            bio_labels(row['raw_cell'], row['spans'])
        except ValueError:
            excluded['incomplete_or_unrepresentable_spans'] += 1
            continue
        seen.add(text)
        training.append(row)
    return training, dict(excluded)


def span_metrics(rows, prediction_key='predicted_spans'):
    counts = {field: Counter(tp=0, fp=0, fn=0) for field in FIELDS}
    exact = 0
    for row in rows:
        gold = {span_key(span) for span in row['expected_spans']}
        predicted = {span_key(span) for span in row[prediction_key]}
        exact += gold == predicted
        for field in FIELDS:
            truth = {s for s in gold if s[0] == field}
            guess = {s for s in predicted if s[0] == field}
            counts[field].update(tp=len(truth & guess), fp=len(guess - truth), fn=len(truth - guess))
    def scores(count):
        tp, fp, fn = (count[k] for k in ('tp', 'fp', 'fn'))
        return dict(count, expected=tp+fn, predicted=tp+fp,
                    precision=tp/(tp+fp) if tp+fp else None,
                    recall=tp/(tp+fn) if tp+fn else None,
                    f1=2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else None)
    total = Counter(tp=0, fp=0, fn=0)
    for count in counts.values():
        total.update(count)
    return {'cells': len(rows), 'exact_cells': exact, 'micro': scores(total),
            'fields': {field: scores(count) for field, count in counts.items()}}


def predict(raw, vectorizer, heads):
    parts = tokens(raw)
    if not parts:
        return []
    matrix = vectorizer.transform(features(raw, parts))
    labels = {field: [head] * len(parts) if isinstance(head, str) else head.predict(matrix).tolist()
              for field, head in heads.items()}
    return decode(raw, parts, labels)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--dataset', required=True, type=Path)
    cli.add_argument('--reviewed', required=True, type=Path, help='Exported labels.jsonl')
    cli.add_argument('--output', type=Path)
    args = cli.parse_args()
    import joblib
    import sklearn
    from sklearn.feature_extraction import DictVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.exceptions import ConvergenceWarning
    import warnings
    from parsers import parse_lesson_cell

    rows = [json.loads(line) for line in args.dataset.read_text(encoding='utf-8').splitlines()]
    reviewed = [json.loads(line) for line in args.reviewed.read_text(encoding='utf-8').splitlines()]
    if not reviewed or any(r['label_status'] != 'confirmed_boundaries' or not r['decision']['complete'] for r in reviewed):
        raise ValueError('A nonempty explicitly reviewed boundary set is required')
    if any(r['decision'].get('ignored') for r in reviewed):
        raise ValueError('Ignored text needs a masked evaluation protocol; unsupported in this first experiment')
    challenge_path = settings.BASE_DIR / 'tests/fixtures/extraction_challenges.json'
    challenges = json.loads(challenge_path.read_text(encoding='utf-8'))
    heldout_raw = [r['raw_cell'] for r in reviewed] + [r['raw'] for r in challenges]
    training, exclusions = choose_training(rows, heldout_raw)
    if not training:
        raise ValueError('No eligible training examples')
    x, y = [], {field: [] for field in FIELDS}
    span_counts = Counter()
    for row in training:
        parts, labels = bio_labels(row['raw_cell'], row['spans'])
        x.extend(features(row['raw_cell'], parts))
        for field in FIELDS:
            y[field].extend(labels[field])
            span_counts[field] += labels[field].count('B')
    vectorizer = DictVectorizer()
    matrix = vectorizer.fit_transform(x)
    heads, convergence = {}, []
    print(f'Training: {len(training)} cells, {len(x)} tokens, {matrix.shape[1]} features', flush=True)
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
        print(f'{field}: {span_counts[field]} training spans', flush=True)
    swaps = load_yaml(settings.SWAPS_FILE, default={})
    evaluation = []
    for row in reviewed:
        evaluation.append({'id': row['id'], 'kind': 'reviewed', 'raw_cell': row['raw_cell'],
                           'expected_spans': normalized_spans(row['raw_cell'], row['decision']['spans'])})
    for index, row in enumerate(challenges):
        _, notes, _ = extract_annotations(row['raw'])
        lessons = [dict(lesson, annotations=notes) for lesson in row['expected']]
        spans, unresolved = align(row['raw'], lessons, {})
        if unresolved:
            raise ValueError(f'Synthetic expected spans are unresolved: {index}')
        evaluation.append({'id': f'synthetic:{index}', 'kind': 'synthetic_known_diagnostic',
                           'raw_cell': row['raw'], 'expected_spans': normalized_spans(row['raw'], spans)})
    for row in evaluation:
        raw = row['raw_cell']
        row['predicted_spans'] = predict(raw, vectorizer, heads)
        # The old parser has no native offsets. This is explicitly an approximate alignment baseline.
        parsed = parse_lesson_cell(raw, known_subjects=['Математика', 'Тестирование ИС'], known_classrooms=['1207'])
        aligned, unresolved = align(raw, parsed, swaps)
        row['parser_aligned_spans'] = normalized_spans(raw, aligned)
        row['parser_alignment_unresolved'] = unresolved
        row['parser_output'] = parsed
    partitions = {kind: {'model': span_metrics([r for r in evaluation if r['kind'] == kind]),
                         'parser_with_approximate_alignment': span_metrics([r for r in evaluation if r['kind'] == kind], 'parser_aligned_spans')}
                  for kind in sorted({r['kind'] for r in evaluation})}
    output = args.output or settings.DATA_DIR / 'extraction_ml' / datetime.now().strftime('%Y-%m-%d_%H-%M-%S-%f')
    output.mkdir(parents=True, exist_ok=False)
    artifact = {'fields': FIELDS, 'vectorizer': vectorizer, 'heads': heads, 'schema_version': 1}
    joblib.dump(artifact, output / 'model.joblib', compress=3)
    hashes = {str(path.resolve()): hashlib.sha256(path.read_bytes()).hexdigest() for path in
              [args.dataset, args.reviewed, challenge_path, Path(__file__), settings.SWAPS_FILE,
               settings.BASE_DIR / 'extraction_dataset.py', settings.BASE_DIR / 'parsers.py',
               settings.BASE_DIR / 'lesson_annotations.py']}
    summary = {'training_cells': len(training), 'training_tokens': len(x), 'feature_count': matrix.shape[1],
               'training_spans': dict(span_counts), 'exclusions': exclusions, 'metrics': partitions,
               'near_duplicate_ratio': NEAR_DUPLICATE_RATIO, 'sklearn_version': sklearn.__version__,
               'convergence_warnings': convergence, 'input_and_code_sha256': hashes,
               'limitations': ['Training boundaries are weak labels, not manually verified truth.',
                   'Only single-lesson cells; identities and normalized values are not predicted.',
                   'Reviewed set is small and was visible during development; not a blind test.',
                   'Near-duplicate exclusion uses text similarity >=0.85; shared templates can still leak.',
                   'Synthetic diagnostics are known examples, not real-world accuracy estimates.',
                   'Separate field heads can predict overlapping or inconsistent spans.',
                   'Parser baseline offsets are reconstructed approximately and can undercount correct parsing.',
                   'Rare fields need more examples. No confidence calibration or automatic application.']}
    for name, data in [('summary.json', summary), ('predictions.json', evaluation),
                       ('training_manifest.json', [{'id': r['id'], 'raw_cell': r['raw_cell']} for r in training])]:
        (output / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    lines = ['# Первый эксперимент извлечения', '',
             f'Обучение: {len(training)} строк с предварительными границами. Модель не подключена к расписанию.', '',
             '| Набор | Строк | Полностью совпали границы | F1 точных границ |', '|---|---:|---:|---:|']
    for kind, metrics in partitions.items():
        m = metrics['model']
        lines.append(f"| {kind} | {m['cells']} | {m['exact_cells']} | {m['micro']['f1']:.3f} |")
    lines += ['', 'Это небольшой диагностический набор, не оценка точности на всём потоке.',
              'По каждому полю: summary.json. Фрагменты и ошибки: predictions.json.', '']
    for row in evaluation:
        lines += [f"## {row['id']}", '', '```text', row['raw_cell'], '```', '']
        for field in FIELDS:
            gold = [s['text'] for s in row['expected_spans'] if s['field'] == field]
            predicted = [s['text'] for s in row['predicted_spans'] if s['field'] == field]
            if gold or predicted:
                lines.append(f'- {field}: ожидалось {json.dumps(gold,ensure_ascii=False)}; модель {json.dumps(predicted,ensure_ascii=False)}')
        lines.append('')
    (output / 'README.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(json.dumps({'output': str(output), 'training_cells': len(training), 'metrics': partitions}, ensure_ascii=False))


if __name__ == '__main__':
    main()

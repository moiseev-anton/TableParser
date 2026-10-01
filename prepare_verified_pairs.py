"""Export partially supervised extraction data; do not train or replace a model."""
import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from difflib import SequenceMatcher
from pathlib import Path

from config.settings import settings
from extraction_ml import normalized_raw, tokens, NEAR_DUPLICATE_RATIO
from file_utils import read_json, save_json, digest


def close_text(a, b):
    matcher = SequenceMatcher(None, normalized_raw(a), normalized_raw(b), autojunk=False)
    return (matcher.real_quick_ratio() >= NEAR_DUPLICATE_RATIO
            and matcher.quick_ratio() >= NEAR_DUPLICATE_RATIO
            and matcher.ratio() >= NEAR_DUPLICATE_RATIO)


def grouped_roles(rows, references):
    """Transitive near-duplicate groups share the most restrictive role."""
    parents = list(range(len(rows)))
    def root(i):
        while parents[i] != i:
            i = parents[i]
        return i
    for i, row in enumerate(rows):
        for j in range(i):
            if close_text(row['raw_cell'], rows[j]['raw_cell']):
                parents[root(i)] = root(j)
    matches = []
    for row in rows:
        matches.append([dict(source=r['source'], id=r['id'], role=r['role'])
                        for r in references if close_text(row['raw_cell'], r['raw_cell'])])
    result = []
    for i, row in enumerate(rows):
        members = [j for j in range(len(rows)) if root(j) == root(i)]
        heldout = any(m['role'] == 'evaluation' for j in members for m in matches[j])
        result.append(dict(group_id=min(rows[j]['id'] for j in members),
                           split='development_only' if heldout else 'training_candidate',
                           reference_matches=matches[i],
                           reason='group_overlaps_evaluation' if heldout else 'no_known_evaluation_overlap'))
    return result


def partial_labels(row):
    raw = row['raw_cell']
    start, end = row['start'], row['end']
    if row['boundary_status'] != 'human_verified' or raw[start:end] != row['literal']:
        raise ValueError('Unverified or changed literal boundary')
    parts = tokens(raw)
    positions = [i for i, p in enumerate(parts) if start <= p['start'] and p['end'] <= end]
    if not positions or parts[positions[0]]['start'] != start or parts[positions[-1]]['end'] != end:
        raise ValueError('Boundary is incompatible with tokenizer')
    # Null is unknown, NOT O: unreviewed anchors must not become negative labels.
    labels = [None] * len(parts)
    for n, i in enumerate(positions):
        labels[i] = 'B' if n == 0 else 'I'
    return parts, labels


def prepare(confirmation, output):
    review = read_json(confirmation)
    source = settings.BASE_DIR / review['source']
    if digest(source) != review['source_sha256']:
        raise ValueError('Reviewed source hash changed')
    originals = {r['id']: r for r in read_json(source)}
    rows = review['records']
    if len({r['id'] for r in rows}) != len(rows):
        raise ValueError('Duplicate confirmation ids')
    with closing(sqlite3.connect(settings.KNOWLEDGE_DB.resolve().as_uri()+'?mode=ro', uri=True)) as db:
        active = {r[0]: (r[1], json.loads(r[2]), json.loads(r[3])) for r in db.execute(
            'SELECT id,raw_cell,context,output FROM confirmed_corrections WHERE id NOT IN '
            '(SELECT correction_id FROM correction_revocations)')}
    for row in rows:
        original = originals[row['id']]
        if original['raw_cell'] != row['raw_cell'] or original['sources'] != row['sources']:
            raise ValueError('Confirmation provenance changed')
        for key in ('field', 'start', 'end', 'literal', 'confirmed_value'):
            if row[key] != original['pair'][key]:
                raise ValueError('Confirmation differs from reviewed pair')
        if not row['sources'] or any(active.get(s['id']) != (s['raw'], s['context'], s['output'])
                                     for s in row['sources']):
            raise ValueError('Source confirmation revoked or changed; regenerate preparation')
    config = read_json(settings.CONFIG_DIR/'extraction_proposals.json')
    model_dir = (settings.BASE_DIR/config['model']).parent
    paths = [(model_dir/'training_manifest.json', 'training'),
             (model_dir/'predictions.json', 'evaluation'),
             (settings.BASE_DIR/'tests/fixtures/reported_lesson_cases.json', 'evaluation')]
    references = []
    for path, role in paths:
        for i, ref in enumerate(read_json(path)):
            if ref.get('raw_cell'):
                references.append(dict(raw_cell=ref['raw_cell'], id=ref.get('id', str(i)),
                                       source=str(path), role=role))
    dataset = []
    for row, grouping in zip(rows, grouped_roles(rows, references)):
        parts, labels = partial_labels(row)
        dataset.append(dict(id=row['id'], raw_cell=row['raw_cell'], **grouping,
            tokens=parts, supervised_field=row['field'], partial_bio_labels=labels,
            verified_span=dict(field=row['field'],start=row['start'],end=row['end'],text=row['literal']),
            identification_target=row['confirmed_value'], sources=row['sources'],
            boundary_status='human_verified', full_lesson_spans_verified=False,
            compatible_with_current_full_label_trainer=False))
    output.mkdir(parents=True, exist_ok=False)
    save_json(output/'dataset.json', dataset)
    summary = dict(examples=len(dataset), groups=len({r['group_id'] for r in dataset}),
                   splits=dict(Counter(r['split'] for r in dataset)),
                   independent_test_examples=0, near_duplicate_threshold=NEAR_DUPLICATE_RATIO,
                   automatic_training=False, confirmation_sha256=digest(confirmation),
                   source_sha256=digest(source), code_sha256=digest(Path(__file__)),
                   reference_sha256={str(p):digest(p) for p,_ in paths},
                   limitations=['Only displayed spans are supervised; null labels must be masked.',
                                'Similarity grouping is heuristic; unknown previous exposure is possible.',
                                'Identification targets are context-specific, not global aliases.',
                                'Existing full-label trainer cannot consume this partial-label dataset.'])
    save_json(output/'summary.json', summary)
    (output/'README.md').write_text(
        '# Подтверждённые фрагменты для обучения\n\n'
        f'Примеров: {len(dataset)}, групп похожих строк: {summary["groups"]}.\n\n'
        f'Назначение: {summary["splits"]}. Независимого теста здесь нет.\n\n'
        'В partial_bio_labels null означает непроверенный токен, а не O. '
        'Значение identification_target не входит в признаки извлечения. '
        'Для обучения нужен отдельный адаптер частичной разметки; текущий тренер не запускался.\n',
        encoding='utf-8')
    print(summary)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--confirmation', type=Path, required=True)
    cli.add_argument('--output', type=Path, required=True)
    args = cli.parse_args()
    prepare(args.confirmation, args.output)

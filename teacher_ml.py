"""Offline teacher-ranking experiment. Never changes schedules or confirmations."""

import argparse
import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

from config.settings import settings
from knowledge_store import KnowledgeStore
from lesson_annotations import extract_annotations, subject_key

FEATURES = ['surname_similarity', 'initials_similarity', 'exact_name', 'exact_surname',
            'subject_history_share', 'group_history_share', 'group_subject_history_share',
            'subject_recency']


@lru_cache(maxsize=4096)
def name_parts(text):
    text = (text or '').strip().replace('ё', 'е').replace('Ё', 'Е')
    match = re.match(r'([А-Яа-яA-Za-z-]+)(.*)', text)
    if not match:
        return '', ''
    return match[1].casefold(), ''.join(re.findall(r'[А-ЯA-Z]', match[2].upper()))


def teacher_query(raw):
    """Extract a surface name without teacher swaps or using the target label."""
    text, _, _ = extract_annotations(raw)
    text = re.sub(r'\s*\([^()]*\)\s*$', '', text).strip()
    match = re.search(r'([А-ЯЁ][а-яё-]+(?:[.\s]+[А-ЯЁ]\.?(?:\s*[А-ЯЁ]\.?)?)?)\s*$', text)
    return match[1].strip() if match else ''


@lru_cache(maxsize=100000)
def lexical(query, candidate):
    surname, initials = name_parts(query)
    other, other_initials = name_parts(candidate)
    s = SequenceMatcher(None, surname, other).ratio() if surname else 0.0
    i = SequenceMatcher(None, initials, other_initials).ratio() if initials else 0.0
    return [s, i, float((surname, initials) == (other, other_initials)), float(surname == other)]


def candidates(query, catalog, limit=5):
    # Candidate generation never receives the correct teacher ID.
    return sorted(catalog, key=lambda key: (-(0.8 * lexical(query, catalog[key])[0]
                                            + 0.2 * lexical(query, catalog[key])[1]), key))[:limit]


def identity(context):
    return tuple(str(context.get(k, '')) for k in ('sheet_name', 'group', 'date', 'lesson_number'))


def swap_examples(swaps, catalog):
    """Historical spelling examples, not unconditional identity rules."""
    examples, skipped = [], []
    for query, target in swaps.get('teachers', {}).items():
        matches = [key for key, name in catalog.items() if name_parts(name) == name_parts(target)]
        if len(matches) != 1:
            skipped.append({'query': query, 'target': target, 'reason': 'missing_or_ambiguous_target'})
            continue
        ids = candidates(query, catalog)
        if matches[0] not in ids:
            skipped.append({'query': query, 'target': target, 'reason': 'target_outside_candidates'})
            continue
        examples.append({'query': query, 'teacher_id': matches[0], 'ids': ids,
                         'features': [lexical(query, catalog[key]) + [0.0] * 4 for key in ids]})
    return examples, skipped


def canonical_subject(value, swaps):
    aliases = {subject_key(k): subject_key(v) for k, v in swaps.get('subjects', {}).items()}
    value, visited = subject_key(value), set()
    while value in aliases and value not in visited:
        visited.add(value)
        value = aliases[value]
    if value in visited and aliases.get(value) != value:
        raise ValueError('Cycle in subject swaps')
    return value


def top_proposal(ids, scores):
    order = sorted(range(len(ids)), key=lambda i: -scores[i])
    margin = scores[order[0]] - scores[order[1]] if len(order) > 1 else None
    ambiguous = margin is not None and abs(margin) <= 1e-12
    return order, None if ambiguous else ids[order[0]], margin


def read_dataset(store, source):
    snapshot = store.load_catalog(source.rstrip('/'), 'teachers')
    if not snapshot:
        raise ValueError('Run knowledge.py sync before the ML experiment')
    by_name = defaultdict(list)
    catalog = {int(row['id']): row['short_name'] for row in snapshot['items']}
    for key, name in catalog.items():
        by_name[name_parts(name)].append(key)

    def target_id(name):
        ids = by_name[name_parts(name)]
        return ids[0] if len(ids) == 1 else None

    with store.connect() as db:
        observations = db.execute('''SELECT o.*, f.path, f.sha256 FROM observations o
            JOIN archive_files f ON f.id=o.file_id ORDER BY f.path, o.id''').fetchall()
        confirmations = db.execute('''SELECT * FROM confirmed_corrections WHERE id NOT IN
            (SELECT correction_id FROM correction_revocations) ORDER BY id''').fetchall()
    manual, manual_keys = [], set()
    for row in confirmations:
        context, outputs = json.loads(row['context']), json.loads(row['output'])
        if len(outputs) != 1 or not context.get('date') or not context.get('lesson_number'):
            continue
        teacher = target_id(outputs[0].get('teacher'))
        query = teacher_query(row['raw_cell'])
        if teacher is None or not query or name_parts(query) == name_parts(catalog[teacher]):
            continue
        seen = datetime.fromisoformat(row['confirmed_at']).astimezone(timezone(timedelta(hours=3))).isoformat()[:16]
        manual_keys.add(identity(context))
        manual.append(dict(context, raw=row['raw_cell'], query=query, teacher_id=teacher,
                           subject=subject_key(extract_annotations(outputs[0]['subject'])[0]),
                           seen=seen, source=f"confirmation:{row['id']}", kind='confirmed'))
    events, used, counts, hashes = [], set(), Counter(), {}
    for row in observations:
        hashes[row['path']] = row['sha256']
        context, outputs = json.loads(row['context']), json.loads(row['output'])
        if len(outputs) != 1:
            counts['excluded_multiple_lessons'] += 1
            continue
        key = identity(context)
        if key in manual_keys:
            counts['excluded_manual_control_event'] += 1
            continue
        if key in used:
            counts['excluded_later_snapshot'] += 1
            continue
        # First observation only, even if a later snapshot corrects it.
        used.add(key)
        teacher = target_id(outputs[0].get('teacher'))
        query = teacher_query(row['raw_cell'])
        if teacher is None or not query or not outputs[0].get('subject'):
            counts['excluded_missing_or_ambiguous_name'] += 1
            continue
        stamp = re.search(r'(\d{4}-\d{2}-\d{2})_(\d{2})-(\d{2})', Path(row['path']).name)
        if not stamp:
            raise ValueError('Archive file has no observation timestamp')
        seen = f'{stamp[1]}T{stamp[2]}:{stamp[3]}'
        # An earlier schedule is evidence of an assignment, not actual attendance.
        ready = max(seen, (datetime.fromisoformat(context['date']) + timedelta(days=1)).isoformat()[:16])
        events.append(dict(context, raw=row['raw_cell'], query=query, teacher_id=teacher,
                           subject=subject_key(extract_annotations(outputs[0]['subject'])[0]),
                           seen=seen, ready=ready, source=f"{Path(row['path']).name}:{row['record_numbers']}", kind='archive'))
    return catalog, events, manual, dict(counts), hashes, snapshot['fetched_at']


class History:
    def __init__(self):
        self.subject = Counter()
        self.group = Counter()
        self.pair = Counter()
        self.subject_total = Counter()
        self.group_total = Counter()
        self.pair_total = Counter()
        self.last = {}

    def add(self, event):
        subject, group, teacher = event['subject'], (event['sheet_name'], event['group']), event['teacher_id']
        self.subject[subject, teacher] += 1
        self.group[group, teacher] += 1
        self.pair[group, subject, teacher] += 1
        self.subject_total[subject] += 1
        self.group_total[group] += 1
        self.pair_total[group, subject] += 1
        self.last[subject, teacher] = max(event['date'], self.last.get((subject, teacher), event['date']))

    def features(self, request, teacher, catalog):
        subject, group = request['subject'], (request['sheet_name'], request['group'])
        last = self.last.get((subject, teacher))
        age = (datetime.fromisoformat(request['seen'][:10]) - datetime.fromisoformat(last)).days if last else None
        return lexical(request['query'], catalog[teacher]) + [
            self.subject[subject, teacher] / max(1, self.subject_total[subject]),
            self.group[group, teacher] / max(1, self.group_total[group]),
            self.pair[group, subject, teacher] / max(1, self.pair_total[group, subject]),
            math.exp(-max(0, age) / 30) if age is not None else 0.0,
        ]


def feature_groups(events, requests, catalog):
    timeline = sorted(events, key=lambda event: event['ready'])
    history, position, groups = History(), 0, []
    for request in sorted(requests, key=lambda event: (event['seen'], event['source'], event['kind'])):
        while position < len(timeline) and timeline[position]['ready'] < request['seen']:
            history.add(timeline[position])
            position += 1
        ids = candidates(request['query'], catalog)
        groups.append({'request': request, 'ids': ids,
                       'features': [history.features(request, key, catalog) for key in ids]})
    return groups


def augment(event, catalog):
    surname, initials = name_parts(catalog[event['teacher_id']])
    seed = int(hashlib.sha256(encode_key(event).encode()).hexdigest()[:8], 16)
    letter = 'АБВГДЕЖЗИКЛМНОПРСТУФХЦЧШЭЮЯ'[seed % 26]
    if initials and letter == initials[0]:
        letter = 'Я' if letter != 'Я' else 'А'
    mutated = f'{surname.capitalize()} {letter}.{initials[1:]}.'.rstrip('.') + '.'
    return [dict(event, query=surname.capitalize(), kind='synthetic_surname_only'),
            dict(event, query=mutated, kind='synthetic_initial_typo')]


def encode_key(event):
    return json.dumps([event[k] for k in ('seen', 'date', 'group', 'subject', 'teacher_id')], ensure_ascii=False)


def predict(model, groups, catalog):
    results = []
    for group in groups:
        request, ids = group['request'], group['ids']
        scores = model.predict_proba(group['features'])[:, 1].tolist()
        order, proposal, margin = top_proposal(ids, scores)
        gold = request['teacher_id']
        exact = [key for key in ids if name_parts(request['query']) == name_parts(catalog[key])]
        results.append({'source': request['source'], 'kind': request['kind'],
                        'context': {k: request[k] for k in ('date', 'lesson_number', 'group', 'sheet_name')},
                        'query': request['query'], 'subject': request['subject'], 'raw_cell': request['raw'],
                        'expected_teacher': catalog[gold], 'candidate_recall': gold in ids,
                        'exact_correct': len(exact) == 1 and exact[0] == gold,
                        'string_correct': ids[0] == gold, 'model_correct': ids[order[0]] == gold,
                        'exact_resolved': len(exact) == 1,
                        'suggested_teacher': catalog[proposal] if proposal is not None else None,
                        'ambiguous_top': proposal is None, 'score_margin': margin,
                        'proposal_correct': proposal == gold,
                        'candidates': [{'id': ids[i], 'teacher': catalog[ids[i]], 'rank_score': scores[i],
                                        'features': dict(zip(FEATURES, group['features'][i]))} for i in order]})
    return results


def metrics(rows):
    return {'count': len(rows), **{key: sum(row[key] for row in rows) for key in
            ('candidate_recall', 'exact_resolved', 'exact_correct', 'string_correct', 'model_correct',
             'ambiguous_top', 'proposal_correct')}}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--split-date', default='2026-08-01')
    cli.add_argument('--output', type=Path)
    cli.add_argument('--without-swaps', action='store_true', help='Baseline without YAML training examples or subject aliases')
    args = cli.parse_args()
    datetime.strptime(args.split_date, '%Y-%m-%d')
    import sklearn
    from sklearn.linear_model import LogisticRegression
    import yaml

    store = KnowledgeStore(settings.KNOWLEDGE_DB)
    catalog, events, manual, exclusions, hashes, catalog_time = read_dataset(store, settings.API_BASE_URL)
    swaps = {} if args.without_swaps else yaml.safe_load(settings.SWAPS_FILE.read_text(encoding='utf-8'))
    examples, skipped_swaps = swap_examples(swaps, catalog)
    for event in events + manual:
        event['subject'] = canonical_subject(event['subject'], swaps)
    train_events = [event for event in events if event['seen'][:10] < args.split_date]
    test_events = [event for event in events if event['seen'][:10] >= args.split_date]
    if not train_events or not test_events:
        raise ValueError('Split must leave both training and test events')
    train_requests = [request for event in train_events for request in [event] + augment(event, catalog)]
    train_groups = feature_groups(events, train_requests, catalog)
    x, y = [], []
    for group in train_groups:
        x.extend(group['features'])
        y.extend(int(key == group['request']['teacher_id']) for key in group['ids'])
    # YAML has no dates, subject or group: never fabricate historical assignments.
    for example in examples:
        x.extend(example['features'])
        y.extend(int(key == example['teacher_id']) for key in example['ids'])
    model = LogisticRegression(C=1.0, class_weight='balanced', max_iter=500, random_state=42)
    model.fit(x, y)
    requests = [request for event in test_events for request in [event] + augment(event, catalog)] + manual
    results = predict(model, feature_groups(events, requests, catalog), catalog)
    partitions = {kind: metrics([row for row in results if row['kind'] == kind])
                  for kind in sorted({row['kind'] for row in results})}
    real_dirty = [row for row in results if row['kind'] == 'archive'
                  and name_parts(row['query']) != name_parts(row['expected_teacher'])]
    partitions['archive_nonexact_only'] = metrics(real_dirty)
    known_queries = {name_parts(row['query']) for row in examples}
    for row in results:
        row['query_seen_in_teacher_swaps'] = name_parts(row['query']) in known_queries
    partitions['archive_nonexact_not_in_swaps'] = metrics([
        row for row in real_dirty if not row['query_seen_in_teacher_swaps']])
    output = args.output or settings.DATA_DIR / 'ml' / datetime.now().strftime('%Y-%m-%d_%H-%M-%S-%f')
    output.mkdir(parents=True, exist_ok=False)
    summary = {'split_date': args.split_date, 'training_events': len(train_events), 'training_candidate_rows': len(x),
               'test_events': len(test_events), 'metrics': partitions, 'exclusions': exclusions,
               'catalog_fetched_at': catalog_time, 'input_sha256': hashes, 'sklearn_version': sklearn.__version__,
               'code_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
               'swaps_enabled': not args.without_swaps, 'teacher_swap_examples': len(examples),
               'skipped_teacher_swaps': skipped_swaps,
               'subject_aliases': len(swaps.get('subjects', {})),
               'swaps_sha256': hashlib.sha256(settings.SWAPS_FILE.read_bytes()).hexdigest() if swaps else None,
               'limitations': ['Archive labels are unreviewed; first snapshot per event only.',
                   'Current catalog is used for all dates; historical roster is unavailable.',
                   'Archive filename timestamps approximate label availability; edit timestamps are unknown.',
                   'Only single-lesson cells with a target in the unambiguous current catalog are included.',
                   'Synthetic cases are separate from real typos; scores are not calibrated confidence.',
                   'Manual control cases were known during development but excluded from training and history.',
                   'History describes scheduled assignments, not verified attendance. No automatic application.']}
    summary['limitations'].append('YAML examples have unknown collection dates; overlap is reported, not a blind historical test.')
    artifact = {'features': FEATURES, 'coefficients': model.coef_[0].tolist(), 'intercept': model.intercept_[0],
                'classes': model.classes_.tolist(), 'catalog': catalog, 'split_date': args.split_date}
    for name, data in [('summary.json', summary), ('model.json', artifact), ('predictions.json', results),
                       ('swaps.json', swaps), ('swap_examples.json', examples),
                       ('test_events.json', test_events), ('manual_events.json', manual)]:
        (output / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    (output / 'training_events.json').write_text(json.dumps(train_events, ensure_ascii=False, indent=2), encoding='utf-8')
    lines = ['# Эксперимент ранжирования преподавателей', '',
             'Числа — количество правильных ответов, не оценка вероятности. Модель не подключена к расписанию.', '',
             '| Набор | Всего | Верный в кандидатах | Точное совпадение | Сходство строк | ML top-1 | Ничья ML |', '|---|---|---|---|---|---|---|']
    for kind, values in partitions.items():
        lines.append('| ' + ' | '.join([kind] + [str(values[k]) for k in
                     ('count', 'candidate_recall', 'exact_correct', 'string_correct', 'model_correct', 'ambiguous_top')]) + ' |')
    lines += ['', 'Полные ограничения и состав выборки: summary.json. Предложения и признаки: predictions.json.',
              'Модель обучена на предварительных архивных метках и искусственных искажениях; это первый эксперимент, не готовый автокорректор.']
    (output / 'README.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(json.dumps({'output': str(output), 'training_events': len(train_events), 'metrics': partitions}, ensure_ascii=False))


if __name__ == '__main__':
    main()

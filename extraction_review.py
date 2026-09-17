"""Review character boundaries separately from schedule-value confirmations."""

import argparse
import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from config.settings import settings
from knowledge_store import encode
from lesson_annotations import extract_annotations

LABELS_DB = settings.DATA_DIR / 'extraction_labels.sqlite3'


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def save_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def targets(row):
    lesson, = row['lessons']
    subject, embedded, _ = extract_annotations(lesson.get('subject') or '')
    result = {'subject': subject} if subject else {}
    for field in ('teacher', 'classroom', 'part', 'subgroup'):
        if lesson.get(field):
            result[field] = lesson[field]
    annotations = lesson.get('annotations') or embedded
    for index, note in enumerate(annotations):
        result[f'annotation:{index}'] = note['raw']
    return result


def tags(row):
    raw = row['raw_cell']
    result = set()
    fields = targets(row)
    if any(key.startswith('annotation:') for key in fields):
        result.add('annotation')
    result.update(field for field in ('part', 'subgroup') if field in fields)
    if '/' in raw:
        result.add('slash_in_subject')
    if raw.count('(') != raw.count(')'):
        result.add('broken_brackets')
    if re.search(r'(?<![\w])[а-яё]+\s+[А-ЯЁ]\.', raw):
        result.add('lowercase_name')
    if 'teacher' not in fields:
        result.add('no_teacher')
    if row['unresolved']:
        result.add('alignment_needs_edit')
    if not result:
        result.add('ordinary')
    return result


def select_rows(rows, limit):
    # Keep exact raw text in the existing test partition; select once per raw.
    pool = sorted((r for r in rows if r['split'] == 'test' and len(r['lessons']) == 1
                   and not r.get('multiple_output_variants', False)),
                  key=lambda r: (r['output_status'] != 'confirmed_output', r['id']))
    selected, covered, raw_seen = [], set(), set()
    while pool and len(selected) < limit:
        row = max(pool, key=lambda r: (len(tags(r) - covered), not bool(r['unresolved'])))
        pool.remove(row)
        if row['raw_cell'] in raw_seen:
            continue
        selected.append(row)
        covered.update(tags(row))
        raw_seen.add(row['raw_cell'])
    return selected


def make_item(row, dataset, digest):
    expected = targets(row)
    spans = []
    for span in row['spans']:
        target = span['field']
        if target == 'annotation':
            matching = [key for key, value in expected.items() if key.startswith('annotation:') and value == span['value']]
            if len(matching) != 1:
                continue
            target = matching[0]
        spans.append({key: span[key] for key in ('start', 'end', 'text')} | {'target': target})
    return {'schema_version': 1, 'id': row['id'], 'status': 'pending',
            'source': {'dataset': str(Path(dataset).resolve()), 'sha256': digest},
            'raw_cell': row['raw_cell'], 'targets': expected, 'split': row['split'],
            'sources': row['sources'], 'selection_tags': sorted(tags(row)),
            'decision': {'spans': spans, 'absent': {}, 'ignored': [], 'complete': False, 'reviewer': '', 'evidence': ''}}


def validate(item, source):
    if item.get('schema_version') != 1 or item['id'] != source['id']:
        raise ValueError('Unsupported schema or source ID changed')
    if item['raw_cell'] != source['raw_cell'] or item['targets'] != targets(source) or item['split'] != source['split']:
        raise ValueError('Source text, target values or split changed; boundary review cannot edit schedule values')
    decision = item['decision']
    if decision.get('complete') is not True:
        raise ValueError('Explicit complete=true is required after checking all fields')
    if not isinstance(decision.get('reviewer'), str) or not decision['reviewer'].strip() or not isinstance(decision.get('evidence'), str) or not decision['evidence'].strip():
        raise ValueError('Reviewer and evidence are required')
    spans, absent, raw = decision.get('spans'), decision.get('absent'), item['raw_cell']
    if not isinstance(spans, list) or not isinstance(absent, dict):
        raise ValueError('Spans must be a list; absent must be an object')
    found, seen = set(), set()
    for span in spans:
        if not isinstance(span, dict) or set(span) != {'start', 'end', 'text', 'target'}:
            raise ValueError('Each span requires start, end, text and target only')
        start, end, target = span['start'], span['end'], span['target']
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(raw):
            raise ValueError('Invalid character offsets')
        if span['text'] != raw[start:end] or not span['text'].strip():
            raise ValueError('Span text must equal the exact raw substring')
        if target not in item['targets']:
            raise ValueError('Unknown target field')
        key = (start, end, target)
        if key in seen:
            raise ValueError('Duplicate span')
        seen.add(key)
        found.add(target)
    for i, span in enumerate(spans):
        for other in spans[i + 1:]:
            if max(span['start'], other['start']) < min(span['end'], other['end']):
                pair = {span['target'].split(':')[0], other['target'].split(':')[0]}
                if pair != {'annotation', 'part'}:
                    raise ValueError('Overlapping fields require separate structural review')
    for target, reason in absent.items():
        if target not in item['targets'] or target in found or not isinstance(reason, str) or not reason.strip():
            raise ValueError('Absent targets require a reason and cannot also have spans')
    if found | set(absent) != set(item['targets']):
        raise ValueError('Every target needs a span or an explicit absence reason')
    covered = {position for span in spans for position in range(span['start'], span['end'])}
    ignored = decision.get('ignored', [])
    if not isinstance(ignored, list):
        raise ValueError('Ignored fragments must be a list')
    for fragment in ignored:
        if not isinstance(fragment, dict) or set(fragment) != {'start', 'end', 'text', 'reason'}:
            raise ValueError('Ignored fragment requires offsets, text and reason')
        start, end = fragment['start'], fragment['end']
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(raw):
            raise ValueError('Invalid ignored offsets')
        if fragment['text'] != raw[start:end] or not isinstance(fragment['reason'], str) or not fragment['reason'].strip():
            raise ValueError('Ignored fragment requires exact text and a reason')
        positions = set(range(start, end))
        if positions & covered:
            raise ValueError('Ignored text overlaps labeled or already ignored text')
        covered.update(positions)
    if any(char.isalnum() and index not in covered for index, char in enumerate(raw)):
        raise ValueError('Unlabeled letters or digits remain; label them or explicitly explain ignored text')
    return decision


def load_source(item):
    path = Path(item['source']['dataset'])
    if hashlib.sha256(path.read_bytes()).hexdigest() != item['source']['sha256']:
        raise ValueError('Source dataset changed')
    with path.open(encoding='utf-8') as stream:
        for line in stream:
            row = json.loads(line)
            if row['id'] == item['id']:
                return row
    raise ValueError('Source example not found')


def connect(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute('''CREATE TABLE IF NOT EXISTS boundary_reviews (
        id INTEGER PRIMARY KEY, item_id TEXT NOT NULL, payload TEXT NOT NULL,
        created_at TEXT NOT NULL, UNIQUE(item_id, payload))''')
    db.execute('''CREATE TABLE IF NOT EXISTS boundary_revocations (
        review_id INTEGER PRIMARY KEY, reviewer TEXT NOT NULL, reason TEXT NOT NULL,
        created_at TEXT NOT NULL)''')
    return db


def confirm(path, db_path=LABELS_DB):
    item = read_json(path)
    source = load_source(item)
    validate(item, source)
    payload = {k: item[k] for k in ('id', 'raw_cell', 'targets', 'split', 'decision', 'source')}
    payload['label_status'] = 'confirmed_boundaries'
    db = connect(db_path)
    try:
        with db:
            encoded = encode(payload)
            existing = db.execute('SELECT id FROM boundary_reviews WHERE item_id=? AND payload=?', (item['id'], encoded)).fetchone()
            if existing:
                review_id = existing['id']
                if db.execute('SELECT 1 FROM boundary_revocations WHERE review_id=?', (review_id,)).fetchone():
                    raise ValueError('This decision was revoked; provide a revised decision or evidence')
            else:
                review_id = db.execute('INSERT INTO boundary_reviews(item_id,payload,created_at) VALUES(?,?,?)',
                    (item['id'], encoded, datetime.now(timezone.utc).isoformat())).lastrowid
    finally:
        db.close()
    item.update(status='confirmed_boundaries', boundary_review_id=review_id)
    save_json(path, item)
    return review_id


def export_labels(db_path, output):
    db = connect(db_path)
    try:
        # Latest explicit revision wins. Revoking it does not revive an old answer.
        rows = db.execute('''SELECT * FROM boundary_reviews WHERE id IN
            (SELECT MAX(id) FROM boundary_reviews GROUP BY item_id)
            AND id NOT IN (SELECT review_id FROM boundary_revocations) ORDER BY id''').fetchall()
    finally:
        db.close()
    labels, signatures = [], {}
    for row in rows:
        label = json.loads(row['payload'])
        signature = encode([label['targets'], sorted(label['decision']['spans'], key=encode),
                            label['decision']['absent'], sorted(label['decision'].get('ignored', []), key=encode)])
        raw = label['raw_cell']
        if raw in signatures and signatures[raw] != signature:
            raise ValueError('Conflicting reviewed boundaries for the same raw text; resolve before export')
        if raw not in signatures:
            labels.append(label)
        signatures[raw] = signature
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    with (output / 'labels.jsonl').open('w', encoding='utf-8', newline='') as stream:
        for label in labels:
            stream.write(json.dumps(label, ensure_ascii=False) + '\n')
    save_json(output / 'manifest.json', {'labels': len(labels), 'excluded_from_training_raw': sorted(signatures),
        'purpose': 'Reviewed diagnostic set; not a blind accuracy estimate. Exact raw variants must stay out of training.'})
    return len(labels)


def render(directory):
    directory = Path(directory)
    lines = ['# Проверка границ извлечения', '',
        'Здесь проверяются фрагменты исходной строки, а не только правильные значения. '
        'Подтверждения этой очереди не меняют расписание.', '',
        'Для каждой записи проверьте все поля и отсутствие лишнего значимого текста. '
        'Числа — позиции символов: начало включительно, конец исключительно. '
        'Преподавателя и кабинет выделяем без окружающих скобок; примечание — вместе со скобками, если они есть.', '',
        'Можно сообщить в чате ID правильных записей, а для ошибочных — поле и точный фрагмент. '
        'Пропущенные поля нужно дополнить перед подтверждением. Для CLI см. docs/extraction-review.md.', '']
    for path in sorted(directory.glob('*.json')):
        item = read_json(path)
        if 'decision' not in item:
            continue
        lines += [f"## {item['id']}", '', f"Статус: {item['status']}. [JSON]({path.name})", '',
                  '```text', item['raw_cell'], '```', '']
        found = set()
        for span in item['decision']['spans']:
            found.add(span['target'])
            lines.append(f"- **{span['target']}** [{span['start']}:{span['end']}]: {json.dumps(span['text'],ensure_ascii=False)} → {json.dumps(item['targets'][span['target']],ensure_ascii=False)}")
        for target in item['targets']:
            if target not in found:
                reason = item['decision']['absent'].get(target)
                lines.append(f"- **{target}**: " + (f'отсутствует в тексте — {reason}' if reason else 'ГРАНИЦЫ НЕ ЗАДАНЫ'))
        for fragment in item['decision'].get('ignored', []):
            lines.append(f"- **Пропускаем**: {json.dumps(fragment['text'],ensure_ascii=False)} — {fragment['reason']}")
        lines.append('')
    (directory / 'README.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--db', type=Path, default=LABELS_DB)
    sub = cli.add_subparsers(dest='command', required=True)
    prepare = sub.add_parser('prepare')
    prepare.add_argument('dataset', type=Path)
    prepare.add_argument('--limit', type=int, default=12)
    prepare.add_argument('--output', type=Path, required=True)
    setter = sub.add_parser('set-span')
    setter.add_argument('file', type=Path)
    setter.add_argument('--target', required=True)
    setter.add_argument('--text', required=True)
    setter.add_argument('--occurrence', type=int)
    accept = sub.add_parser('confirm')
    accept.add_argument('file', type=Path)
    accept.add_argument('--reviewer', required=True)
    accept.add_argument('--evidence', required=True)
    accept.add_argument('--complete', action='store_true')
    show = sub.add_parser('render')
    show.add_argument('directory', type=Path)
    export = sub.add_parser('export')
    export.add_argument('--output', type=Path, required=True)
    revoke = sub.add_parser('revoke')
    revoke.add_argument('id', type=int)
    revoke.add_argument('--reviewer', required=True)
    revoke.add_argument('--reason', required=True)
    args = cli.parse_args()
    if args.command == 'prepare':
        if not 1 <= args.limit <= 100:
            cli.error('limit must be 1..100')
        rows = [json.loads(line) for line in args.dataset.read_text(encoding='utf-8').splitlines()]
        selected = select_rows(rows, args.limit)
        digest = hashlib.sha256(args.dataset.read_bytes()).hexdigest()
        args.output.mkdir(parents=True, exist_ok=False)
        for row in selected:
            save_json(args.output / (row['id'] + '.json'), make_item(row, args.dataset, digest))
        render(args.output)
        print(f'Prepared {len(selected)} pending boundary reviews: {args.output}')
    elif args.command == 'render':
        render(args.directory)
    elif args.command == 'set-span':
        item = read_json(args.file)
        if args.target not in item['targets'] or not args.text.strip():
            cli.error('Unknown target or empty text')
        matches = list(re.finditer(re.escape(args.text), item['raw_cell']))
        if not matches or (args.occurrence is None and len(matches) != 1):
            cli.error('Text missing or repeated; specify --occurrence for a repeated exact substring')
        index = (args.occurrence if args.occurrence is not None else 1) - 1
        if not 0 <= index < len(matches):
            cli.error('Invalid occurrence')
        match = matches[index]
        item['decision']['spans'] = [s for s in item['decision']['spans'] if s['target'] != args.target] + [
            {'target': args.target, 'start': match.start(), 'end': match.end(), 'text': match[0]}]
        item['decision']['absent'].pop(args.target, None)
        item['decision']['complete'] = False
        item['status'] = 'pending'
        save_json(args.file, item)
        render(args.file.parent)
    elif args.command == 'confirm':
        item = read_json(args.file)
        item['decision'].update(reviewer=args.reviewer, evidence=args.evidence, complete=args.complete)
        validate(item, load_source(item))
        save_json(args.file, item)
        print(f'Boundary review ID: {confirm(args.file, args.db)}')
        render(args.file.parent)
    elif args.command == 'export':
        print(f'Exported {export_labels(args.db, args.output)} reviewed examples')
    elif args.command == 'revoke':
        if not args.reviewer.strip() or not args.reason.strip():
            cli.error('Reviewer and reason are required')
        db = connect(args.db)
        try:
            with db:
                if not db.execute('SELECT 1 FROM boundary_reviews WHERE id=?', (args.id,)).fetchone():
                    cli.error('Boundary review not found')
                db.execute('INSERT OR IGNORE INTO boundary_revocations VALUES(?,?,?,?)',
                    (args.id, args.reviewer, args.reason, datetime.now(timezone.utc).isoformat()))
        finally:
            db.close()
        print('Boundary review revoked; older revisions are not restored')


if __name__ == '__main__':
    main()

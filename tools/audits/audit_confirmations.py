"""Read-only inventory of repeated decisions; no automatic rule promotion."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta
from pathlib import Path

from file_utils import read_json, save_json
from file_utils import digest

FIELDS = ('subject', 'teacher', 'classroom', 'part', 'subgroup', 'annotations')
CONTEXT = ('sheet_name', 'group', 'date', 'lesson_number')


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def business(lessons):
    result = []
    for row in lessons:
        item = {f:row.get(f, 0 if f in ('part','subgroup') else None) for f in FIELDS}
        item['annotations'] = sorted((dict(kind=a.get('kind'),text=a.get('text'))
                                      for a in row.get('annotations',[])), key=encoded)
        result.append(item)
    return sorted(result, key=encoded)


def summarize(rows):
    buckets = defaultdict(list)
    for row in rows:
        if not row.get('revoked_at'):
            c = row['context']
            buckets[(row['raw_cell'], c['sheet_name'], c['group'])].append(row)
    result = []
    for (raw,sheet,group), entries in sorted(buckets.items()):
        values = {encoded(business(r['output'])) for r in entries}
        field_conflicts = [f for f in FIELDS if len({encoded([l[f] for l in business(r['output'])])
                                                      for r in entries}) > 1]
        dates = sorted({r['context']['date'] for r in entries if r['context'].get('date')})
        changed = sorted({f for r in entries for f in r.get('changed_fields',[])})
        result.append(dict(raw_cell=raw, sheet_name=sheet, group=group,
            correction_ids=[r['id'] for r in entries], confirmation_count=len(entries),
            distinct_occurrences=len({encoded(r['context']) for r in entries}),
            lesson_dates=dates, review_days=sorted({r['confirmed_at'][:10] for r in entries}),
            consistent=len(values)==1, conflicting_fields=field_conflicts,
            business_variants=[json.loads(v) for v in sorted(values)],
            technical_variants=len({encoded(r['output']) for r in entries}),
            changed_fields=changed,
            baseline_missing_ids=[r['id'] for r in entries if r.get('baseline') is None],
            candidate='conflict' if len(values)>1 else 'repeat_across_dates' if len(dates)>1
                      else 'repeat_same_date' if len(entries)>1 else 'single_confirmation'))
    return result


def audit(db_path, review_root, output):
    # SQLite read transaction provides a consistent snapshot, including WAL data.
    with sqlite3.connect(db_path.resolve().as_uri()+'?mode=ro', uri=True) as db:
        db.row_factory = sqlite3.Row
        rows = [dict(r) for r in db.execute('SELECT c.*,r.revoked_at FROM confirmed_corrections c '
                'LEFT JOIN correction_revocations r ON r.correction_id=c.id ORDER BY c.id')]
    for row in rows:
        for field in ('context','output'):
            row[field] = json.loads(row[field])
    snapshots, hashes = defaultdict(list), {}
    wanted = {r['raw_cell'] for r in rows}
    for path in sorted(review_root.glob('*/run.json')):
        try:
            stamp = datetime.strptime(path.parent.name,'%Y-%m-%d_%H-%M-%S-%f').replace(
                tzinfo=timezone(timedelta(hours=3)))
        except ValueError:
            continue
        run = read_json(path)
        grouped = defaultdict(list)
        for row in run.get('parser_output',[]):
            if row['raw_cell'] in wanted:
                key = (row['raw_cell'],) + tuple(str(row.get(f,'')) for f in CONTEXT)
                grouped[key].append({f:row.get(f,[] if f in ('annotations','diagnostics') else None)
                                     for f in FIELDS+('diagnostics',)})
        if grouped:
            hashes[str(path.resolve())] = digest(path)
        for key, lessons in grouped.items():
            snapshots[key].append((stamp, str(path), lessons))
    for row in rows:
        key = (row['raw_cell'],) + tuple(str(row['context'].get(f,'')) for f in CONTEXT)
        prior = [s for s in snapshots[key] if s[0] <= datetime.fromisoformat(row['confirmed_at'])]
        row['baseline'] = prior[-1][2] if prior else None
        row['baseline_source'] = prior[-1][1] if prior else None
        row['changed_fields'] = []
        if prior:
            a,b = business(row['baseline']), business(row['output'])
            row['structure_changed'] = len(a)!=len(b) or [(r['part'],r['subgroup']) for r in a] != [(r['part'],r['subgroup']) for r in b]
            row['changed_fields'] = [f for f in FIELDS if [r[f] for r in a] != [r[f] for r in b]]
    groups = summarize(rows)
    active = [r for r in rows if not r['revoked_at']]
    stats = dict(total=len(rows), active=len(active), revoked=len(rows)-len(active),
        unique_raw=len({r['raw_cell'] for r in active}), raw_group_buckets=len(groups),
        candidates=dict(Counter(g['candidate'] for g in groups)),
        changed_fields=dict(Counter(f for r in active for f in r['changed_fields'])),
        baseline_missing=sum(r['baseline'] is None for r in active),
        diagnostic_only_variation=sum(g['consistent'] and g['technical_variants']>1 for g in groups))
    output.mkdir(parents=True, exist_ok=False)
    save_json(output/'decisions.json', rows)
    save_json(output/'groups.json', groups)
    save_json(output/'summary.json', dict(stats=stats, source_db=str(db_path.resolve()),
        decisions_sha256=digest(output/'decisions.json'), input_sha256=hashes,
        code_sha256=digest(Path(__file__)), automatic_application=False,
        limitations=['Current active-decision inventory, not a temporal backtest.',
            'Review days and lesson dates are distinct; repeated rows in one batch are not independent votes.',
            'Diagnostics and annotation raw spellings are excluded only from business agreement.',
            'No baseline means no claim about which field was corrected. No inferred surname alias.']))
    lines = ['# Аудит подтверждений', '',
        f"Всего {len(rows)}, активных {len(active)}, отозванных {len(rows)-len(active)}.",
        f"Уникальных raw_cell: {stats['unique_raw']}; сочетаний с листом и группой: {len(groups)}.", '',
        'Это список кандидатов для проверки, не разрешение на автоматическое применение.', '',
        '| ID подтверждений | Группа | Дат занятий | Дней подтверждения (UTC) | Статус | Различающиеся поля |',
        '|---|---|---:|---:|---|---|']
    for g in groups:
        lines.append('| '+ ' | '.join([','.join(map(str,g['correction_ids'])),g['group'],str(len(g['lesson_dates'])),
            str(len(g['review_days'])),g['candidate'],', '.join(g['conflicting_fields']) or '—'])+' |')
    for g in groups:
        if not g['consistent']:
            lines += ['', '## Противоречие: '+g['group'], '',g['raw_cell'],'',
                      '```json',json.dumps(g['business_variants'],ensure_ascii=False,indent=2),'```']
    (output/'README.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(stats)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db',type=Path,default=Path('data/knowledge.sqlite3'))
    parser.add_argument('--reviews',type=Path,default=Path('data/review'))
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    audit(args.db,args.reviews,args.output)


if __name__ == '__main__':
    main()

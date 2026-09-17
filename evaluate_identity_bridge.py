"""Diagnostic bridge report on already reviewed structures; never modifies schedules."""

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from config.settings import settings
from extraction_identity import reconcile
from extraction_review import read_json, save_json
from knowledge_store import KnowledgeStore
from teacher_advisor import TeacherAdvisor


def evaluate(graphs_path, pack, teacher_run, output):
    rows = read_json(graphs_path)
    manifest = read_json(pack / 'manifest.json')
    items = [read_json(pack / (ident + '.json')) for ident in manifest['ids']]
    items += read_json(pack / 'development_proposals.json')
    contexts = {}
    for item in items:
        sources = [s for variant in item['archive_variants'] for s in variant['sources'] if s.get('file')]
        sources.sort(key=lambda s: (Path(s['file']).name, json.dumps(s.get('context'), sort_keys=True)))
        for source in sources:
            match = re.search(r'(\d{4}-\d{2}-\d{2})_(\d{2})-(\d{2})', Path(source['file']).name)
            if match and source.get('context'):
                contexts[item['raw_cell']] = (source['context'], f'{match[1]}T{match[2]}:{match[3]}', source)
                break
    store = KnowledgeStore(settings.KNOWLEDGE_DB)
    snapshot = store.load_catalog((settings.API_BASE_URL or '').rstrip('/'), 'teachers')
    if not snapshot:
        raise ValueError('Local teacher catalog required')
    catalog = {int(r['id']): r['short_name'] for r in snapshot['items']}
    advisor = TeacherAdvisor(teacher_run, catalog)
    results, counts = [], Counter()
    for row in rows:
        context, seen, source = contexts.get(row['raw_cell'], (None, None, None))
        decisions = reconcile(row['graph'], advisor, context=context, seen=seen)
        results.append({'id': row['id'], 'raw_cell': row['raw_cell'], 'role': row['role'],
                        'context_source': source, 'history_as_of': seen, 'lessons': decisions})
        counts.update(r['status'] for r in decisions)
        counts.update('reason_' + reason for r in decisions for reason in r['extraction_reasons'])
        counts.update('other_field_' + d['reason'] for r in decisions for d in r['other_field_differences'])
        counts['identity_matches_supplied_teacher'] += sum(r.get('matches_supplied_teacher') is True for r in decisions)
        counts['identity_differs_from_supplied_teacher'] += sum(r.get('matches_supplied_teacher') is False for r in decisions)
    output.mkdir(parents=True, exist_ok=False)
    save_json(output / 'decisions.json', results)
    paths = [graphs_path, pack / 'manifest.json', pack / 'development_proposals.json',
             teacher_run / 'model.json', teacher_run / 'training_events.json', teacher_run / 'test_events.json',
             teacher_run / 'swaps.json', Path(__file__), settings.BASE_DIR / 'extraction_identity.py',
             settings.BASE_DIR / 'teacher_advisor.py', settings.BASE_DIR / 'teacher_ml.py']
    paths += [pack / (ident + '.json') for ident in manifest['ids']]
    save_json(output / 'summary.json', {'cells': len(rows), 'counts': dict(counts),
        'input_sha256': {str(p.resolve()): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths},
        'catalog_snapshot_id': snapshot['id'],
        'limitations': ['Known diagnostic cases, no independent or temporal accuracy claim.',
            'Structure supplied from reviewed values; exact extraction agreement is with weak spans.',
            'Historical cases without verified date/group are not identified.',
            'Context is earliest available source occurrence; teacher features use only earlier ready events and exclude that occurrence.',
            'Frozen teacher weights can include later training data; feature cutoff alone is not temporal model evaluation.',
            'Scores are not probabilities. Proposal agreement is not authorization for automatic application.']})
    lines = ['# Согласование извлечения и преподавателей', '',
             'Это диагностика на знакомых структурах. Решения не применяются к расписанию. '
             'Сначала проверяется согласованность извлечения с предварительной привязкой, затем вызывается идентификация. '
             'Отсутствие контекста не заменяется выдуманной группой или текущей датой.', '',
             '| ID | Занятие | Статус | Извлечённый преподаватель | Предложение | Причины |',
             '|---|---|---|---|---|---|']
    for row in results:
        for lesson in row['lessons']:
            values = [row['id'], lesson['lesson'], lesson['status'], lesson['extracted'].get('teacher', '—'),
                      lesson['identity'].get('suggested_teacher') or '—', ', '.join(lesson['extraction_reasons'])]
            lines.append('| ' + ' | '.join(str(v).replace('|', '\\|') for v in values) + ' |')
    lines += ['', '## Расхождения остальных полей', '',
              'Они сохраняются отдельно от идентификации преподавателя. Включение короткого маркера '
              'в более длинный фрагмент ML само по себе не означает неправильное значение.', '']
    for row in results:
        for lesson in row['lessons']:
            for difference in lesson['other_field_differences']:
                lines.append('- ' + row['id'] + ', ' + lesson['lesson'] + ': ' + json.dumps(difference, ensure_ascii=False))
    (output / 'README.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(json.dumps(dict(counts), ensure_ascii=False))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('graphs', 'pack', 'teacher-run', 'output'):
        cli.add_argument('--' + name, type=Path, required=True)
    args = cli.parse_args()
    evaluate(args.graphs, args.pack, args.teacher_run, args.output)

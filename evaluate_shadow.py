"""Read-only shadow comparison from fresh raw cells, without reviewed structure input."""

import argparse
import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from config.loader import load_yaml
from config.settings import settings
from container import build
from extraction_identity import reconcile
from extraction_ml import normalized_raw
from extraction_review import read_json, save_json
from extraction_structure import attach_ml, build_graph
from extraction_v2 import predict_joint
from parsers import parse_lesson_cell
from review_queue import CONTEXT_FIELDS, item_id, process_lessons
from teacher_advisor import TeacherAdvisor


def read_cells(path):
    cells = defaultdict(list)
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        if not set(CONTEXT_FIELDS + ('raw_cell', 'subject', 'teacher', 'classroom', 'part', 'subgroup')) <= set(reader.fieldnames or []):
            raise ValueError('Missing schedule columns')
        for row in reader:
            if None in row or any(v is None for v in row.values()):
                raise ValueError('Malformed source CSV')
            key = tuple(row[f] for f in CONTEXT_FIELDS) + (row['raw_cell'],)
            cells[key].append(row)
    return cells


def values(rows):
    return sorted((r.get('subject') or '', r.get('teacher') or '', r.get('classroom') or '',
                   int(r.get('part') or 0), int(r.get('subgroup') or 0)) for r in rows)


def evaluate(source, extraction_run, teacher_run, output):
    import joblib
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    stamp = re.search(r'(\d{4}-\d{2}-\d{2})_(\d{2})-(\d{2})', source.name)
    if not stamp:
        raise ValueError('Source filename needs an observation timestamp')
    seen = f'{stamp[1]}T{stamp[2]}:{stamp[3]}'
    cells = read_cells(source)
    ctx = build(settings.API_BASE_URL)
    snapshot = ctx.store.load_catalog((settings.API_BASE_URL or '').rstrip('/'), 'teachers')
    advisor = TeacherAdvisor(teacher_run, {int(r['id']): r['short_name'] for r in snapshot['items']})
    model = joblib.load(extraction_run / 'model.joblib')
    swaps = load_yaml(settings.SWAPS_FILE, default={})
    training = {normalized_raw(r['raw_cell']) for r in read_json(extraction_run / 'training_manifest.json')}
    cache, segment_cache, reports, counts = {}, {}, [], Counter()

    def predict(text):
        if text not in segment_cache:
            segment_cache[text] = predict_joint(text, model['vectorizer'], model['heads'])
        return segment_cache[text]

    for number, (key, saved) in enumerate(cells.items(), 1):
        context, raw = dict(zip(CONTEXT_FIELDS, key[:-1])), key[-1]
        if raw not in cache:
            parsed = parse_lesson_cell(raw, **ctx.parser_context)
            try:
                graph = attach_ml(build_graph(raw, parsed, swaps), predict)
                cache[raw] = (parsed, graph, None)
            except ValueError as error:
                cache[raw] = (parsed, None, str(error))
        parsed, graph, graph_error = cache[raw]
        baseline, queue = process_lessons([dict(r, **context, raw_cell=raw) for r in parsed], ctx)
        decisions = reconcile(graph, advisor, context=context, seen=seen) if graph else []
        differences = []
        if values(baseline) != values(saved):
            differences.append('current_baseline_differs_from_saved_values')
        if graph_error:
            differences.append('unsupported_structure')
        if graph and graph['issues']:
            differences.append('unresolved_links')
        if any(d['status'] != 'identity_proposal' for d in decisions):
            differences.append('extraction_or_identity_needs_review')
        if any(d.get('matches_supplied_teacher') is False for d in decisions):
            differences.append('identity_differs_from_parser')
        if any(d['other_field_differences'] for d in decisions):
            differences.append('other_field_boundaries_differ')
        counts['cells'] += 1
        counts['baseline_lessons'] += len(baseline)
        counts['baseline_queue_cells'] += bool(queue)
        counts['cells_with_differences'] += bool(differences)
        counts['exact_raw_seen_in_extraction_training'] += normalized_raw(raw) in training
        counts.update(differences)
        counts.update('status_' + d['status'] for d in decisions)
        reports.append({'id': item_id(raw, context), 'context': context, 'raw_cell': raw,
                        'parser': parsed, 'baseline': baseline, 'saved_values': saved,
                        'baseline_review_reasons': queue[0]['reasons'] if queue else [],
                        'graph_error': graph_error, 'decisions': decisions, 'differences': differences})
        if number % 300 == 0:
            print(f'Compared {number}/{len(cells)} cells', flush=True)
    if hashlib.sha256(source.read_bytes()).hexdigest() != source_hash:
        raise ValueError('Source changed during comparison')
    output.mkdir(parents=True, exist_ok=False)
    save_json(output / 'cells.json', reports)
    save_json(output / 'graphs.json', {raw: graph for raw, (_, graph, _) in cache.items()})
    paths = [source, extraction_run / 'model.joblib', extraction_run / 'training_manifest.json',
             teacher_run / 'model.json', teacher_run / 'training_events.json', teacher_run / 'test_events.json',
             teacher_run / 'swaps.json', settings.SWAPS_FILE] + [settings.BASE_DIR / name for name in
             ('evaluate_shadow.py', 'extraction_structure.py', 'extraction_identity.py', 'extraction_v2.py',
              'parsers.py', 'lesson_annotations.py', 'teacher_advisor.py', 'teacher_names.py', 'teacher_ml.py', 'review_queue.py')]
    save_json(output / 'summary.json', {'counts': dict(counts), 'unique_raw': len(cache),
        'input_sha256': {str(p.resolve()): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths},
        'history_as_of': seen, 'catalog_snapshot_id': snapshot['id'],
        'limitations': ['Shadow diagnostic, not independent accuracy. Latest available file can have been inspected before.',
            'Structure comes from current parser, not from saved or confirmed lesson values.',
            'Baseline uses current scoped confirmations, which may postdate the source snapshot.',
            'Saved CSV values are a comparison, not assumed ground truth. Comparison excludes annotations/diagnostics.',
            'ML agreement uses weak linked boundaries. Earlier feature history does not make frozen weights temporally independent.',
            'Differences are not automatically errors or review tasks. No changes applied.']})
    grouped = defaultdict(list)
    for r in reports:
        if r['differences']:
            grouped[r['raw_cell']].append(r)
    lines = ['# Параллельное сравнение на свежей выгрузке', '',
             f'Ячеек: {len(cells)}. Строк с расхождениями (без повторов): {len(grouped)}.', '',
             'Это диагностический отчёт, не очередь обязательного подтверждения. '
             'Структура взята из текущего парсера. Сохранённая выгрузка и текущие подтверждения показаны для сравнения.', '']
    for raw, entries in grouped.items():
        row = entries[0]
        lines += ['## ' + row['id'], '', '```text', raw, '```', '',
                  f'Появлений: {len(entries)}. Причины: ' + ', '.join(sorted({d for r in entries for d in r['differences']})), '',
                  '```json', json.dumps([{'context': r['context'], 'decisions': r['decisions'],
                                         'graph_error': r['graph_error']} for r in entries[:1]], ensure_ascii=False, indent=2), '```', '']
    (output / 'README.md').write_text('\n'.join(lines), encoding='utf-8')
    print(json.dumps({'output': str(output), 'unique_difference_raw': len(grouped), 'counts': dict(counts)}, ensure_ascii=False))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('source', 'extraction-run', 'teacher-run', 'output'):
        cli.add_argument('--' + name, type=Path, required=True)
    args = cli.parse_args()
    evaluate(args.source, args.extraction_run, args.teacher_run, args.output)

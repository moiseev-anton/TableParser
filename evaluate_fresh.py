"""Evaluate a frozen teacher model and parser on files outside its input manifest."""

import argparse
import csv
import hashlib
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

from audit_archive import audit, fingerprint
from config.settings import settings
from container import build
from parsers import parse_lesson_cell
from review_queue import item_id, process_lessons, proposed, write_queue
from teacher_advisor import TeacherAdvisor
from teacher_ml import identity


def choose_files(paths, known_hashes):
    selected, excluded, seen = [], [], set(known_hashes)
    for path in sorted(paths, key=lambda p: (p.name, p.parent != settings.DATA_DIR / 'archive', str(p))):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        reason = None
        if digest in seen:
            reason = 'known_or_duplicate_content'
        else:
            with path.open(encoding='utf-8-sig', newline='') as stream:
                reader = csv.DictReader(stream)
                # Generated results are not human labels, even if stored in data/.
                if 'parse_source' in (reader.fieldnames or []):
                    reason = 'generated_output_requires_explicit_review'
        if reason:
            excluded.append({'file': str(path), 'reason': reason})
        else:
            selected.append(path)
            seen.add(digest)
    return selected, excluded


def classify(context, raw, old_events, old_raw, manual_events):
    return {'new_event': identity(context) not in old_events,
            'new_raw': raw not in old_raw,
            'previously_confirmed_event': identity(context) in manual_events}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--output', type=Path)
    args = cli.parse_args()
    pointer = json.loads(settings.TEACHER_MODEL_POINTER.read_text(encoding='utf-8'))
    model_dir = settings.DATA_DIR / 'ml' / pointer['directory']
    manifest = json.loads((model_dir / 'summary.json').read_text(encoding='utf-8'))
    paths, excluded = choose_files(list((settings.DATA_DIR / 'archive').glob('schedule_from_google_*.csv'))
                                  + list(settings.DATA_DIR.glob('schedule_from_google_*.csv')),
                                  manifest['input_sha256'].values())
    if not paths:
        raise SystemExit('No new eligible schedule files')
    old_events, old_raw = set(), set()
    # Read the exact baseline files, not newly imported or updated labels.
    for filename, expected in manifest['input_sha256'].items():
        path = Path(filename)
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f'Baseline file changed: {path}')
        with path.open(encoding='utf-8-sig', newline='') as stream:
            for row in csv.DictReader(stream):
                old_events.add(identity(row))
                old_raw.add(row['raw_cell'])
    manual = json.loads((model_dir / 'manual_events.json').read_text(encoding='utf-8'))
    manual_events = {identity(row) for row in manual}
    ctx = build(settings.API_BASE_URL)
    snapshot = ctx.store.load_catalog((settings.API_BASE_URL or '').rstrip('/'), 'teachers')
    advisor = TeacherAdvisor(model_dir, {int(r['id']): r['short_name'] for r in snapshot['items']})
    summary, cases, _ = audit(paths, lambda raw: parse_lesson_cell(raw, **ctx.parser_context))
    counts = Counter(events=0, semantic_matches=0, new_event=0, new_raw=0,
                     previously_confirmed_event=0, new_event_teacher_cases=0,
                     new_event_proposals=0, new_event_proposal_agreements=0)
    statuses, queue, unique = Counter(), {}, set()
    for case in cases:
        source = case['source']
        context = {key: str(source[key]) for key in ('sheet_name', 'group', 'date', 'lesson_number')}
        novelty = classify(context, case['raw_cell'], old_events, old_raw, manual_events)
        case['novelty'] = novelty
        # First fresh snapshot per event only for metrics, retain all snapshots in cases.
        event_key = identity(context)
        case['first_fresh_event'] = event_key not in unique
        unique.add(event_key)
        rows = [{**context, **row, 'raw_cell': case['raw_cell'], 'subgroup': row.get('subgroup', 0)}
                for row in case['parser_output']]
        if not rows:
            rows = [{**context, 'raw_cell': case['raw_cell'], 'subject': None, 'teacher': None,
                     'classroom': None, 'subgroup': 0, 'part': 0, 'diagnostics': ['parser_failed']}]
        _, items = process_lessons(rows, ctx)
        decision = ctx.store.lookup_applicable(case['raw_cell'], context)
        if decision['status'] == 'confirmed':
            case['active_confirmation'] = True
        if not items and not case['semantic_matches'] and decision['status'] != 'confirmed':
            items = [{'id': item_id(case['raw_cell'], context), 'status': 'pending',
                      'raw_cell': case['raw_cell'], 'context': context, 'reasons': ['archive_disagreement'],
                      'conflicting_correction_ids': [], 'parser_output': proposed(rows),
                      'decision': {'lessons': proposed(rows), 'reviewer': '', 'evidence': ''}}]
        teacher_issue = any('teacher' in reason for item in items for reason in item['reasons'])
        suggestion = None
        if teacher_issue or 'teacher' in case['different_fields']:
            stamp = re.search(r'(\d{4}-\d{2}-\d{2})_(\d{2})-(\d{2})', source['file'])
            if not stamp:
                raise ValueError('Input file has no observation timestamp')
            suggestion = advisor.suggest({'context': context, 'parser_output': proposed(rows)},
                                         seen=f'{stamp[1]}T{stamp[2]}:{stamp[3]}')
            case['teacher_suggestion'] = suggestion
        if case['first_fresh_event']:
            counts['events'] += 1
            counts['semantic_matches'] += case['semantic_matches']
            for flag, value in novelty.items():
                counts[flag] += value
            if suggestion:
                statuses[suggestion['status']] += 1
                if novelty['new_event'] and not novelty['previously_confirmed_event'] and len(case['archive_output']) == 1:
                    counts['new_event_teacher_cases'] += 1
                    if suggestion['status'] == 'proposal':
                        counts['new_event_proposals'] += 1
                        counts['new_event_proposal_agreements'] += suggestion['suggested_teacher'] == case['archive_output'][0]['teacher']
        for item in items:
            if suggestion:
                item['teacher_suggestion'] = suggestion
            item['archive_reference'] = {'label_status': 'unreviewed', 'lessons': case['archive_output']}
            item['novelty'] = novelty
            entry = queue.setdefault(item['id'], item)
            entry.setdefault('sources', []).append(source)
            entry.setdefault('archive_references', []).append(
                {'source': source, 'lessons': case['archive_output'], 'label_status': 'unreviewed'})
    output = args.output or settings.DATA_DIR / 'evaluation' / datetime.now().strftime('%Y-%m-%d_%H-%M-%S-%f')
    output.mkdir(parents=True, exist_ok=False)
    summary.update(unique_event_metrics=dict(counts), suggestion_statuses=dict(statuses),
                   input_sha256=fingerprint(paths), excluded_files=excluded, model_sha256=advisor.model_id,
                   implementation_sha256=fingerprint([Path(__file__), settings.BASE_DIR / 'parsers.py',
                       settings.BASE_DIR / 'teacher_advisor.py', settings.SWAPS_FILE]),
                   limitations=['Archive agreement is not confirmed accuracy.',
                       'Fresh files can repeat old events and raw strings; metrics use first fresh event snapshot.',
                       'Current parser rules, catalog and known subjects were available during development.',
                       'Frozen model/history; fresh labels are not added to training or history.',
                       'Generated CSVs excluded. Confirmed decisions remain authoritative; reference labels require review.'])
    for name, data in [('summary.json', summary), ('cases.json', cases)]:
        (output / name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    write_queue(output / 'review', list(queue.values()))
    (output / 'README.md').write_text(
        '# Проверка на свежих файлах\n\n'
        f'Файлов: {len(paths)}. Ячеек во всех снимках: {len(cases)}. Разных занятий: {counts["events"]}.\n\n'
        f'Новых занятий относительно исходного архива: {counts["new_event"]}. '
        f'Занятий с новой исходной строкой: {counts["new_raw"]}.\n\n'
        f'Совпадение с архивом с учётом примечаний: {counts["semantic_matches"]}/{counts["events"]}. '
        'Это сравнение с архивными ответами, а не подтверждённая точность.\n\n'
        f'Ячеек для просмотра: {len(queue)} — [очередь](review/README.md). '
        'Архивный ответ сохранён отдельно как справочный; проверьте raw_cell перед подтверждением.\n\n'
        'Метрики и ограничения: summary.json. Все сравнения: cases.json. Модель не переобучалась.\n', encoding='utf-8')
    print(json.dumps({'output': str(output), 'files': len(paths), 'metrics': dict(counts),
                      'suggestions': dict(statuses), 'review_items': len(queue)}, ensure_ascii=False))


if __name__ == '__main__':
    main()

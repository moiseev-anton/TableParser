"""Apply explicit cell-level decisions and prepare an editable review queue."""

import hashlib
import json
from collections import defaultdict
from pathlib import Path

from knowledge_store import encode

CONTEXT_FIELDS = ('sheet_name', 'group', 'date', 'lesson_number')
LESSON_FIELDS = ('subject', 'teacher', 'classroom', 'part', 'subgroup', 'annotations', 'diagnostics')


def item_id(raw, context):
    return hashlib.sha256(encode([raw, context]).encode('utf-8')).hexdigest()[:20]


def proposed(rows):
    return [{key: row.get(key, [] if key in ('annotations', 'diagnostics') else
                         0 if key in ('part', 'subgroup') else None)
             for key in LESSON_FIELDS} for row in rows]


def process_lessons(lessons, ctx):
    groups = defaultdict(list)
    for row in lessons:
        groups[tuple(str(row[k]) for k in CONTEXT_FIELDS) + (row['raw_cell'],)].append(row)
    output, queue = [], []
    for key, rows in groups.items():
        context = dict(zip(CONTEXT_FIELDS, key[:-1]))
        raw = key[-1]
        decision = ctx.store.lookup_applicable(raw, context)
        reasons = []
        if decision['status'] == 'confirmed':
            current = [{**rows[0], **lesson, 'annotations': lesson.get('annotations', []),
                        'diagnostics': lesson.get('diagnostics', []), 'notes': ''}
                       for lesson in decision['lessons']]
        else:
            current = [dict(row) for row in rows]
            if decision['status'] == 'conflict':
                reasons.append('conflicting_confirmations')
            for row in current:
                reasons.extend(d for d in row.get('diagnostics', []) if d != 'teacher_vacancy')
                if not row.get('subject'):
                    reasons.append('missing_subject')
                if (not row.get('teacher') and 'teacher_vacancy' not in row.get('diagnostics', [])
                        and not any(a['kind'] == 'self_study' for a in row.get('annotations', []))):
                    reasons.append('missing_teacher')
                for field, service in (('teacher', ctx.teacher_service), ('classroom', ctx.classroom_service)):
                    if row.get(field):
                        if service is None:
                            reasons.append(field + '_catalog_unavailable')
                        elif not service.repo.is_exists(row[field]):
                            reasons.append('unknown_' + field)
            slots = [(r.get('part', 0), r['subgroup']) for r in current]
            if len(slots) != len(set(slots)):
                reasons.append('duplicate_segments')
            if (len({r.get('subject') for r in current}) > 1
                    and not any(r.get('part', 0) for r in current)):
                reasons.append('multiple_subjects_without_time_marker')
        reasons = sorted(set(reasons))
        for row in current:
            row['parse_source'] = 'confirmed' if decision['status'] == 'confirmed' else 'parser'
            row['correction_ids'] = decision['correction_ids']
            row['review_status'] = 'confirmed' if decision['status'] == 'confirmed' else 'needs_review' if reasons else 'parsed'
        output.extend(current)
        if reasons:
            queue.append({'id': item_id(raw, context), 'status': 'pending', 'raw_cell': raw,
                          'context': context, 'reasons': reasons,
                          'conflicting_correction_ids': decision['correction_ids'],
                          'parser_output': proposed(rows),
                          'decision': {'lessons': proposed(current), 'reviewer': '', 'evidence': ''}})
    return output, queue


def write_queue(directory, items, *, parser_output=None, final_output=None):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    if parser_output is not None and final_output is not None:
        (directory / 'run.json').write_text(json.dumps(
            {'parser_output': parser_output, 'final_output': final_output}, ensure_ascii=False, indent=2), encoding='utf-8')
    lines = ['# Очередь проверки', '', f'Ячеек для проверки: {len(items)}.', '',
             'Откройте JSON нужной записи. Измените `decision.lessons`, заполните '
             '`decision.reviewer` и `decision.evidence`. Затем выполните '
             '`python knowledge.py review-confirm <файл.json>`.', '',
             'По умолчанию решение относится только к этому занятию. '
             '`--scope group` явно разрешает повторное применение в той же группе и на том же листе.', '',
             '`teacher_suggestion` содержит справочное предложение ML. Балл не является вероятностью. '
             'Для принятия самостоятельно перенесите выбранное имя в `decision.lessons`; '
             'предложение не меняет решение автоматически. `ambiguous` означает ничью, '
             '`unsupported` — неподдерживаемое извлечение, `unavailable` — модель недоступна.', '',
             '| Запись | Дата, группа | Исходная строка | Причины |', '|---|---|---|---|']
    for item in items:
        name = item['id'] + '.json'
        (directory / name).write_text(json.dumps(item, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        context = item['context']
        label = (context['date'] + ', ' + context['group']).replace('|', '\\|').replace('\n', ' ')
        raw = item['raw_cell'].replace('|', '\\|').replace('\n', ' ').replace('\r', ' ')
        lines.append(f"| [{item['id']}]({name}) | {label} | {raw} | {', '.join(item['reasons'])} |")
    (directory / 'README.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')


def confirm_review(store, path, scope='occurrence'):
    path = Path(path)
    item = json.loads(path.read_text(encoding='utf-8-sig'))
    if item['id'] != item_id(item['raw_cell'], item['context']):
        raise ValueError('Raw text/context changed; create a separate explicit correction instead')
    context = item['context']
    if scope == 'group':
        context = {k: context[k] for k in ('sheet_name', 'group')}
    elif scope != 'occurrence':
        raise ValueError('Unknown scope')
    store.confirm(item['raw_cell'], context, item['decision']['lessons'],
                  item['decision']['reviewer'], item['decision']['evidence'])
    result = store.lookup_applicable(item['raw_cell'], item['context'])
    item['status'] = result['status']
    item['conflicting_correction_ids'] = result['correction_ids'] if result['status'] == 'conflict' else []
    item['confirmed_scope'] = scope
    path.write_text(json.dumps(item, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return item['status']

"""Import explicit CSV confirmations against the original exported baseline."""
import argparse
import csv
import io
import json
from collections import defaultdict
from pathlib import Path

from config.settings import settings
from file_utils import read_json, digest
from knowledge_store import KnowledgeStore, encode, utc_now
from review_queue import CONTEXT_FIELDS, item_id
from schedule_csv import write_schedule, annotation_text


def group(rows, original=None):
    result = defaultdict(list)
    identities = {item_id(raw, json.loads(context)): (raw, context) for raw, context in (original or {})}
    for row in rows:
        if None in row or any(v is None for v in row.values()):
            raise ValueError('Повреждённая строка CSV')
        context = {k: row[k] for k in CONTEXT_FIELDS}
        source = identities.get(row.get('review_cell_id'))
        if source:
            if row['raw_cell'] != source[0] or row['sheet_name'] != json.loads(source[1])['sheet_name']:
                raise ValueError('Изменены raw_cell или исходный лист. Импорт отменён.')
            result[source].append(row)
            continue
        if row.get('review_cell_id') and row['review_cell_id'] != item_id(row['raw_cell'], context):
            raise ValueError('review_cell_id не соответствует raw_cell и контексту. ID нельзя менять.')
        result[(row['raw_cell'], encode(context))].append(row)
    return result


def lessons(rows, validate_slots=True):
    output = []
    for row in rows:
        notes = json.loads(row.get('annotations') or '[]')
        if (row.get('annotation') or '') != annotation_text(notes):
            # Scalar annotation is authoritative for CSV editing. Preserve unchanged
            # structured notes; an edited unknown label remains a custom annotation.
            title = (row.get('annotation') or '').strip()
            kinds = {'Консультация': 'consultation', 'Самостоятельная работа': 'self_study', 'Экзамен': 'exam'}
            notes = [dict(kind=kinds.get(title, 'custom'), text=title, raw=title)] if title else []
        lesson = {f: row[f].strip() or None for f in ('subject', 'teacher', 'classroom')}
        for field in ('part', 'subgroup'):
            value = row[field].strip() or '0'
            if not value.isdecimal():
                raise ValueError(f'{field} должен быть неотрицательным целым числом')
            lesson[field] = int(value)
        lesson.update(annotations=notes, diagnostics=json.loads(row.get('diagnostics') or '[]'))
        output.append(lesson)
    slots = [(r['part'], r['subgroup']) for r in output]
    if validate_slots and len(slots) != len(set(slots)):
        raise ValueError('Дублируются part/subgroup в одной ячейке')
    return output


def baseline(path):
    sidecar = Path(str(path) + '.review.json')
    if sidecar.exists():
        saved = read_json(sidecar)
        if saved.get('schema_version') not in (1, 2):
            raise ValueError('Неизвестная версия исходного снимка')
        return saved['rows']
    stamp = path.stem.removeprefix('schedule_from_google_')
    runs = sorted((path.parent / 'review').glob(stamp + '-*/run.json'))
    if len(runs) != 1:
        raise ValueError('Не найден однозначный исходный результат. Нужен .review.json рядом с CSV.')
    stream = io.StringIO(newline='')
    write_schedule(stream, read_json(runs[0])['final_output'], technical=True)
    return list(csv.DictReader(io.StringIO(stream.getvalue())))


def inspect(path, delete_cells=()):
    original = group(baseline(path))
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        if not {'review_action', 'review_comment'} <= set(reader.fieldnames or []):
            raise ValueError('Добавьте столбцы review_action и review_comment или используйте новую выгрузку.')
        current = group(list(reader), original)
    original_ids = {item_id(raw, json.loads(context)): (raw, context) for raw, context in original}
    deletions = set(delete_cells)
    if deletions - original_ids.keys():
        raise ValueError('Неизвестный ID исходной ячейки для --delete-cell')
    missing = original.keys() - current.keys()
    if current.keys() - original.keys():
        raise ValueError('Изменены raw_cell/контекст либо добавлена новая исходная ячейка. Импорт отменён.')
    if {original_ids[key] for key in deletions} != missing:
        raise ValueError('Удаление всех строк ячейки требует --delete-cell ID; указанная ячейка должна отсутствовать в CSV.')
    plans, warnings = [], []
    for key_id in sorted(deletions):
        raw, encoded = original_ids[key_id]
        plans.append(dict(id=key_id, raw_cell=raw, context=json.loads(encoded),
            before=lessons(original[(raw, encoded)], validate_slots=False), lessons=[], changed=True,
            comment='Явное удаление всех занятий ячейки через --delete-cell', structure_changed=True))
    for key, rows in current.items():
        raw, encoded = key
        old = original[key]
        original_context = json.loads(encoded)
        if any(any(row[k] != str(original_context[k]) for k in CONTEXT_FIELDS) for row in rows):
            warnings.append(dict(id=item_id(raw, original_context), message=
                'Изменены дата, пара или группа: правки сохранены только в CSV. '
                'Вся ячейка исключена из подтверждений БД, чтобы не обучаться на неверном контексте.'))
            continue
        count_changed = len(rows) != len(old)
        if any(r.get('review_cell_id') for r in old) and not all(r.get('review_cell_id') for r in rows):
            raise ValueError('В новых строках нужно сохранить review_cell_id исходной ячейки.')
        actions = [r['review_action'].strip().lower() for r in rows]
        if any(a not in ('', 'confirm', 'confirm_structure') for a in actions):
            raise ValueError('review_action допускает confirm, confirm_structure или пустое значение')
        if count_changed or 'confirm_structure' in actions:
            if not all(a == 'confirm_structure' for a in actions):
                raise ValueError('Новый состав занятий нужно явно подтвердить: confirm_structure во всех оставшихся/добавленных строках ячейки.')
            if not all(r.get('review_cell_id') for r in rows):
                raise ValueError('Для изменения состава занятий нужен review_cell_id. Используйте новую выгрузку.')
        # Restore hidden lesson metadata only for an unambiguous original slot.
        # Explicit columns in legacy CSVs retain their former editing semantics.
        enriched = []
        for row in rows:
            matches = [r for r in old if all((r.get(f) or '0') == (row.get(f) or '0')
                                            for f in ('part', 'subgroup'))]
            metadata = {f: matches[0].get(f, '') for f in ('annotations', 'diagnostics')} if len(matches) == 1 else {}
            enriched.append({**metadata, **row})
        before, after = lessons(old, validate_slots=False), lessons(enriched)
        changed = encode(sorted(before, key=encode)) != encode(sorted(after, key=encode))
        context = json.loads(encoded)
        key_id = item_id(raw, context)
        confirmed = any(a in ('confirm', 'confirm_structure') for a in actions)
        if confirmed and not all(a in ('confirm', 'confirm_structure') for a in actions):
            raise ValueError(f'{key_id}: подтвердите все строки исходной ячейки, включая части/подгруппы')
        if not confirmed:
            if changed or any(r['review_comment'].strip() for r in rows):
                warnings.append(dict(id=key_id, message='Изменения/комментарий без confirm не попадут в БД'))
            continue
        scopes = {r.get('review_scope', '').strip().lower() or 'occurrence' for r in rows}
        if len(scopes) != 1 or not scopes <= {'occurrence', 'group'}:
            raise ValueError('review_scope: occurrence или group, одинаково во всех строках ячейки')
        if scopes == {'group'}:
            context = {k:context[k] for k in ('sheet_name','group')}
        comments = list(dict.fromkeys(r['review_comment'].strip() for r in rows if r['review_comment'].strip()))
        plans.append(dict(id=key_id, raw_cell=raw, context=context, before=before, lessons=after,
                          extraction_proposals=[{k:r.get(k,'') for k in ('extraction_original',
                              'extraction_model_sha256','extraction_proposal_policy','extraction_proposal_reason')}
                              for r in old if r.get('extraction_model_sha256')],
                          prior_confirmation_ids=[r.get('prior_confirmation_ids','') for r in old
                                                  if r.get('prior_confirmation_ids')],
                          changed=changed, comment='; '.join(comments), structure_changed=count_changed,
                          classroom_proposals=[r['classroom_proposal'] for r in old if r.get('classroom_proposal')],
                          subject_proposals=[r['subject_proposal'] for r in old if r.get('subject_proposal')],
                          teacher_proposals=[{k: row.get(k, '') for k in ('teacher_original', 'suggested_teacher',
                              'teacher_proposal_applied', 'teacher_proposal_policy', 'teacher_model_sha256',
                              'teacher_history_policy', 'teacher_history_sha256', 'teacher_history_confirmation_ids')}
                              for row in old if row.get('suggested_teacher')]))
    return plans, warnings


def apply(store, plans, reviewer, csv_hash):
    if not reviewer.strip():
        raise ValueError('Укажите автора подтверждений')
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        for plan in plans:
            matches = db.execute('SELECT id,context,output,evidence FROM confirmed_corrections WHERE raw_cell=? '
                'AND id NOT IN (SELECT correction_id FROM correction_revocations)', (plan['raw_cell'],)).fetchall()
            desired = encode(sorted(plan['lessons'], key=encode))
            revoke = []
            for row in matches:
                scope = json.loads(row['context'])
                if set(plan['context']) == {'sheet_name', 'group'} and all(
                    str(scope.get(k,'')) == str(v) for k,v in plan['context'].items()
                ) and row['output'] != desired:
                    raise ValueError('Групповое правило конфликтует с прежним подтверждением. Сначала разберите конфликт.')
                if not all(str(plan['context'].get(k, '')) == str(v) for k, v in scope.items()):
                    continue
                if row['output'] != desired:
                    if scope != plan['context']:
                        raise ValueError('Конфликт с более широким подтверждением. Оно не будет отозвано для других занятий автоматически.')
                    revoke.append(row['id'])
            if not revoke and any(row['context'] == encode(plan['context']) and row['output'] == desired
                                  and row['evidence'].startswith(f'CSV review {csv_hash};') for row in matches):
                continue
            evidence = (f'CSV review {csv_hash}; replaces={revoke}; ' + (plan['comment'] or 'Явное confirm владельца')
                        + '; teacher_proposals=' + encode(plan.get('teacher_proposals', []))
                        + '; prior_confirmation_ids=' + encode(plan.get('prior_confirmation_ids', [])))
            evidence += '; extraction_proposals=' + encode(plan.get('extraction_proposals', []))
            evidence += '; classroom_proposals=' + encode(plan.get('classroom_proposals', []))
            evidence += '; subject_proposals=' + encode(plan.get('subject_proposals', []))
            from subject_feedback import classify
            feedback = classify(plan.get('subject_proposals', []), plan['lessons'])
            old_slots = sorted((r.get('part',0),r.get('subgroup',0)) for r in plan.get('before',[]))
            new_slots = sorted((r.get('part',0),r.get('subgroup',0)) for r in plan['lessons'])
            if plan.get('structure_changed') or old_slots != new_slots:
                for row in feedback: row['status'] = 'unresolved_structure'
            evidence += '; subject_feedback=' + encode(feedback)
            store.confirm(plan['raw_cell'], plan['context'], plan['lessons'], reviewer, evidence, _db=db)
            for correction_id in revoke:
                db.execute('INSERT INTO correction_revocations VALUES(?,?,?,?)',
                           (correction_id, reviewer, evidence, utc_now()))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('file', nargs='?', type=Path)
    cli.add_argument('--apply', action='store_true', help='Сохранить явные confirm в БД')
    cli.add_argument('--reviewer', default='')
    cli.add_argument('--delete-cell', action='append', default=[], help='Явно подтвердить удаление ВСЕХ строк исходной ячейки по review_cell_id')
    args = cli.parse_args()
    paths = sorted(settings.DATA_DIR.glob('schedule_from_google_*.csv'))
    path = args.file or (paths[-1] if paths else None)
    if path is None:
        cli.error('Нет CSV для проверки')
    before_hash = digest(path)
    plans, warnings = inspect(path, args.delete_cell)
    print(json.dumps(dict(confirmations=plans, warnings=warnings), ensure_ascii=False, indent=2))
    if args.apply:
        if digest(path) != before_hash:
            raise ValueError('CSV изменился во время проверки')
        apply(KnowledgeStore(settings.KNOWLEDGE_DB), plans, args.reviewer, before_hash)
        print(f'Подтверждено ячеек: {len(plans)}. CSV не изменён.')
    else:
        print('Это просмотр. Для сохранения добавьте --apply --reviewer "Ваше имя".')

"""Prefill reviewed CSV values conservatively; never confirm or train on them."""

import copy
import math
import json

from review_queue import CONTEXT_FIELDS, item_id
from teacher_names import full_name_key
from teacher_advisor import identification_input

POLICY_VERSION = 'teacher_prefill_v1'


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def decision(item, repo):
    item = identification_input(item)
    suggestion = item.get('teacher_suggestion') or {}
    name = suggestion.get('suggested_teacher')
    if suggestion.get('status') != 'proposal' or not name:
        return False, 'Нет однозначного предложения'
    if set(item['reasons']) != {'unknown_teacher'} or len(item['parser_output']) != 1:
        return False, 'Есть вопросы к извлечению или структуре строки'
    if repo is None:
        return False, 'Локальный справочник недоступен'
    source = item['parser_output'][0].get('teacher')
    if not item['parser_output'][0].get('subject'):
        return False, 'Предмет не выделен'
    if not source or repo.is_exists(source):
        return False, 'Исходное имя отсутствует или уже известно справочнику'
    candidate = repo.get_by_key(name)
    rows = [c for c in suggestion.get('candidates', []) if c.get('teacher') == name]
    if candidate is None or len(rows) != 1 or rows[0].get('id') != candidate.id:
        return False, 'Кандидат исключён, неоднозначен или не совпадает с текущим справочником'
    if suggestion.get('selection_basis') == 'exact_catalog_name':
        if full_name_key(source) is not None and full_name_key(source) == full_name_key(name):
            return True, 'Точное полное имя с различиями форматирования'
        return False, 'Заявленное точное совпадение не подтверждается исходным именем'
    if suggestion.get('selection_basis') != 'model_ranking':
        return False, 'Неизвестное основание предложения'
    top = rows[0]
    features = top.get('features', {})
    score, margin = top.get('rank_score'), suggestion.get('score_margin')
    similarity = features.get('surname_similarity')
    history = [features.get('subject_history_share'), features.get('group_subject_history_share')]
    if not (number(score) and score >= .9 and number(margin) and margin >= .2
            and number(similarity) and similarity >= .8
            and any(number(value) and value > 0 for value in history)):
        return False, 'Недостаточно истории, сходства или перевеса кандидата'
    return True, 'Похожая фамилия, история предмета и выраженный перевес кандидата; требуется проверка'


def prefill_teacher_proposals(lessons, items, ctx):
    result = copy.deepcopy(lessons)
    indexed = {}
    for row in result:
        key = item_id(row['raw_cell'], {k: str(row[k]) for k in CONTEXT_FIELDS})
        indexed.setdefault(key, []).append(row)
    service = getattr(ctx, 'teacher_service', None)
    repo = service.repo if service else None
    for item in items:
        suggestion = item.get('teacher_suggestion')
        if not suggestion:
            continue
        rows = indexed.get(item['id'], [])
        if len(rows) != 1 or item.get('status') != 'pending' or rows[0].get('review_status') == 'confirmed':
            continue
        row = rows[0]
        allowed, reason = decision(item, repo)
        working = identification_input(item)['parser_output']
        if len(working) != 1 or any(row.get(field) != working[0].get(field)
                                   for field in ('subject', 'teacher', 'classroom')):
            allowed, reason = False, 'Предложение относится к другому разбору строки'
        row.update(teacher_original=row.get('teacher') or '',
                   suggested_teacher=suggestion.get('suggested_teacher') or '',
                   teacher_proposal_reason=reason, teacher_proposal_applied=False,
                   teacher_proposal_policy=POLICY_VERSION,
                   teacher_model_sha256=suggestion.get('model_sha256') or '')
        row.update(teacher_history_policy=suggestion.get('teacher_history_policy',''),
                   teacher_history_sha256=suggestion.get('teacher_history_sha256',''),
                   teacher_history_confirmation_ids=json.dumps(
                       suggestion.get('teacher_history_confirmation_ids',[])))
        if allowed and suggestion['suggested_teacher'] != row.get('teacher'):
            row['teacher'] = suggestion['suggested_teacher']
            row['teacher_proposal_applied'] = True
            row['review_status'] = 'needs_review'
            row['parse_source'] = ('extraction_identity_proposal'
                if item.get('extraction_proposal', {}).get('status') == 'applied_for_review'
                else 'ml_proposal')
            # Keep the old JSON workflow consistent with the exported suggestion.
            item['decision']['lessons'][0]['teacher'] = row['teacher']
        item['csv_teacher_prefill'] = dict(applied=row['teacher_proposal_applied'], reason=reason,
                                          policy=POLICY_VERSION, automatic_confirmation=False)
    return result

"""Human-readable explanations from the final review queue, not inferred causes."""
from review_queue import CONTEXT_FIELDS, item_id

REASONS={
    'missing_subject':'В исходном разборе не удалось выделить предмет',
    'missing_teacher':'В исходном разборе не удалось выделить преподавателя',
    'unknown_teacher':'Исходное имя преподавателя не найдено однозначно в локальном справочнике',
    'unknown_classroom':'Кабинет из исходного разбора не найден однозначно в локальном справочнике',
    'teacher_catalog_unavailable':'Локальный справочник преподавателей недоступен',
    'classroom_catalog_unavailable':'Локальный справочник кабинетов недоступен',
    'subject_suggestion':'Предложено исправление предмета; нужно подтверждение',
    'conflicting_confirmations':'Сохранённые подтверждения противоречат друг другу',
    'duplicate_segments':'Повторяются номера частей пары и подгрупп',
    'multiple_subjects_without_time_marker':'Разные предметы не разделены на части пары',
    'unresolved_parenthesis':'Нужно проверить скобки в названии предмета',
    'unresolved_classroom':'Не удалось однозначно выделить кабинет',
    'ambiguous_annotation':'Неоднозначное примечание',
    'annotation_brackets_recovered':'Восстановлены скобки примечания; проверьте границы',
    'classroom_brackets_recovered':'Восстановлены скобки кабинета; проверьте значение',
    'annotation_duration_needs_review':'Нестандартная длительность занятия в примечании',
    'subject_inferred_from_following_segment':'Предмет взят из следующего сегмента; проверьте разделение',
    'empty_parse':'Парсер не вернул занятие',
}


def explain(item):
    text=[]
    for reason in item.get('reasons',[]):
        if reason.startswith('parser_error:'):
            text.append('Ошибка разбора: '+reason.split(':',1)[1])
        else:
            text.append(REASONS.get(reason,'Требуется проверка: '+reason))
    if item.get('prior_confirmation_proposal'):
        text.append('Подставлен результат прежнего подтверждения; для этой ячейки требуется проверка')
    if item.get('extraction_proposal',{}).get('status')=='applied_for_review':
        text.append('ML предложил новое выделение полей; проверьте его по raw_cell')
    teacher=item.get('teacher_suggestion',{})
    if teacher.get('status')=='ambiguous':
        text.append('Нет однозначного кандидата преподавателя')
    detail=item.get('csv_teacher_prefill',{})
    if detail.get('reason'):
        text.append(detail['reason'])
    if any(h.get('status')=='feedback_conflict' for h in item.get('subject_proposals',[])):
        text.append('Исправления предмета противоречат друг другу')
    return '; '.join(dict.fromkeys(text)) or 'Проверьте результат по исходной ячейке'


def attach(rows,items):
    explanations={item['id']:explain(item) for item in items}
    result=[]
    for row in rows:
        ident=item_id(row['raw_cell'],{k:str(row[k]) for k in CONTEXT_FIELDS})
        reason=(explanations.get(ident,'Проверьте результат по исходной ячейке')
                if row.get('review_status')=='needs_review' else '')
        result.append(dict(row,review_reason=reason))
    return result

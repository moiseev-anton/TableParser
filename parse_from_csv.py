# @formatter:off
#  Monkey-патч для jsonapi_client
from api_client import patch_jsonapi_client
patch_jsonapi_client(verbose=True)
# @formatter:on


from datetime import datetime
from typing import List

from check_for_duplicates import check_for_duplicates
from container import build
from sheet import Sheet
from config.settings import settings
from raw_loader import load_latest_raw_sheets
from schedule_csv import write_schedule_file
from review_queue import process_lessons, write_queue
from teacher_advisor import attach_teacher_suggestions
from csv_teacher_proposals import prefill_teacher_proposals
from repeated_confirmations import prefill_repeated_confirmations
from verified_warning_reuse import reuse as reuse_verified_warnings
from verified_teacher_reuse import reuse as reuse_verified_teachers
from csv_extraction_proposals import prefill as prefill_extraction_proposals
from classroom_proposals import prefill as prefill_classroom_proposals
from csv_subject_proposals import attach as attach_subject_proposals
from verified_classroom_reuse import reuse as reuse_verified_classrooms
from parse_summary import summarize, print_summary
from teacher_catalog_format import canonicalize as canonicalize_teacher_format
from review_explanations import attach as attach_review_explanations


def main_parse_raw():
    print("=== Парсинг расписания из самых свежих сырых CSV ===")

    # 1. Загружаем все свежие сырые листы
    ctx = build(settings.API_BASE_URL)
    raw_sheets: List[Sheet] = load_latest_raw_sheets(ctx.parser_context)

    if not raw_sheets:
        print("Нет данных для парсинга")
        return

    # 2. Извлекаем уникальные группы (из всех листов)
    all_groups = set()
    for sheet in raw_sheets:
        all_groups.update(sheet.groups)
    all_groups = sorted(all_groups)

    if not all_groups:
        print("Не было найдено ни одной группы. Файлы не будут сформированы.")
        return

    # 3. Извлекаем уроки из всех листов
    all_lessons = []
    for sheet in raw_sheets:
        all_lessons.extend(sheet.lessons)
        print(f"✓ {sheet.name}: {len(sheet.lessons)} уроков")

    if not all_lessons:
        print("Не было найдено ни одного урока")

    parser_lessons = all_lessons
    all_lessons = canonicalize_teacher_format(parser_lessons,
        ctx.teacher_service.repo if ctx.teacher_service else None)
    all_lessons, review_items = process_lessons(all_lessons, ctx)
    all_lessons, review_items = reuse_verified_teachers(all_lessons, review_items, ctx)
    all_lessons, review_items = reuse_verified_warnings(all_lessons, review_items, ctx)
    all_lessons, review_items = reuse_verified_classrooms(all_lessons, review_items, ctx)
    all_lessons = prefill_repeated_confirmations(all_lessons, review_items, ctx)
    all_lessons = prefill_extraction_proposals(all_lessons, review_items, ctx)
    attach_teacher_suggestions(review_items, ctx)
    all_lessons = prefill_teacher_proposals(all_lessons, review_items, ctx)
    all_lessons = prefill_classroom_proposals(all_lessons, review_items, ctx)
    all_lessons = attach_subject_proposals(all_lessons, review_items, ctx)
    check_for_duplicates(all_lessons)

    # 4–5. Проверяем по локальным справочникам; API обновляется отдельно.
    if ctx.teacher_service:
        print("\nПроверка учителей по базе...")
        all_lessons = ctx.teacher_service.enrich(all_lessons)

    if ctx.classroom_service:
        print("\nПроверка кабинетов по базе...")
        all_lessons = ctx.classroom_service.enrich(all_lessons)

    # 6. Сохраняем финальные файлы
    all_lessons = attach_review_explanations(all_lessons, review_items)
    summary = summarize(parser_lessons, all_lessons, review_items, settings.DATA_DIR / 'review')
    timestamp = datetime.now().strftime('%Y-%m-%d_%H-%M')
    review_dir = settings.DATA_DIR / 'review' / datetime.now().strftime('%Y-%m-%d_%H-%M-%S-%f')
    write_queue(review_dir, review_items, parser_output=parser_lessons, final_output=all_lessons)

    lessons_filename = f"data/schedule_from_google_{timestamp}.csv"
    groups_filename = f"data/groups_from_google_{timestamp}.txt"

    write_schedule_file(lessons_filename, all_lessons)

    with open(groups_filename, 'w', encoding='utf-8') as f:
        f.write('\n'.join(all_groups))

    print(f"\n✅ Парсинг завершён!")
    print(f"   Уроки:  {lessons_filename} ({len(all_lessons)} строк)")
    print(f"   Группы: {groups_filename} ({len(all_groups)} шт)")
    print(f"   Проверка: {review_dir} ({len(review_items)} ячеек)")
    print_summary(summary)


if __name__ == '__main__':
    main_parse_raw()

# @formatter:off
#  Monkey-патч для jsonapi_client
from api_client import patch_jsonapi_client
patch_jsonapi_client(verbose=True)
# @formatter:on


from datetime import datetime
import csv
from typing import List
from jsonapi_client import Session

from check_for_duplicates import check_for_duplicates
from repositories import ClassroomRepository, TeacherRepository
from sheet import Sheet
from config.settings import settings


def get_latest_timestamp() -> str | None:
    """
    Находит самый свежий timestamp из всех raw_*.csv файлов.
    Возвращает строку вида '2026-03-13_14-30-00' или None
    """
    files = list(settings.RAW_SHEETS_DIR.glob("raw_*.csv"))
    if not files:
        return None

    timestamps = []
    for f in files:
        # Извлекаем timestamp из имени: raw_2026-03-13_14-30-00_1_kurs.csv
        parts = f.stem.split('_')
        if len(parts) >= 3:
            ts_candidate = f"{parts[1]}_{parts[2]}"
            try:
                datetime.strptime(ts_candidate, '%Y-%m-%d_%H-%M')
                timestamps.append((ts_candidate, f))
            except ValueError:
                continue

    if not timestamps:
        return None

    # Самый свежий
    latest_ts = max(timestamps, key=lambda x: x[0])[0]
    return latest_ts


def load_latest_raw_sheets() -> List[Sheet]:
    """
    Находит самые свежие raw_*.csv файлы и возвращает список Sheet объектов.
    Каждый Sheet содержит name и rows (готовые для process_sheet).
    """
    latest_ts = get_latest_timestamp()
    if not latest_ts:
        print("Нет сырых CSV файлов в data/raw_sheets/")
        return []

    print(f"Самый свежий timestamp: {latest_ts}")
    print("Обрабатываем файлы с этим timestamp...")

    sheets = []

    for raw_path in settings.RAW_SHEETS_DIR.glob(f"raw_{latest_ts}_*.csv"):
        sheet_name = raw_path.stem.split('_', 3)[-1].replace('_', ' ')
        print(f"   Загрузка: {raw_path.name} → лист '{sheet_name}'")

        with open(raw_path, encoding='utf-8-sig') as f:
            reader = csv.reader(f)
            rows = list(reader)

        sheets.append(Sheet(name=sheet_name, rows=rows))

    print(f"Загружено {len(sheets)} листов из сырых CSV")
    return sheets


def mark_known_teachers(
        lessons: List[dict],
        teacher_repo: TeacherRepository
) -> List[dict]:
    """
    Помечает каждый урок флагом teacher_known = True/False
    в зависимости от наличия учителя в БД по short_name.
    """
    enriched = []
    unknown = set()

    for lesson in lessons:
        lesson_copy = lesson.copy()
        short_name = lesson.get('teacher')

        is_known = teacher_repo.is_exists(short_name) if short_name else False
        lesson_copy['teacher_known'] = is_known

        if not is_known and short_name:
            unknown.add(short_name)

        enriched.append(lesson_copy)

    if unknown:
        print(f"\n⚠️  Неизвестных учителей: {len(unknown)}")
        for name in sorted(unknown):
            print(f"   - {name}")

    return enriched

def mark_known_classrooms(
        lessons: List[dict],
        classroom_repo: ClassroomRepository
) -> List[dict]:
    """
    Помечает каждый урок флагом teacher_known = True/False
    в зависимости от наличия учителя в БД по short_name.
    """
    enriched = []
    unknown = set()

    for lesson in lessons:
        lesson_copy = lesson.copy()
        title = lesson.get('classroom')

        is_known = classroom_repo.is_exists(title) if title else False
        lesson_copy['classroom_known'] = is_known

        if not is_known and title:
            unknown.add(title)

        enriched.append(lesson_copy)

    if unknown:
        print(f"\n⚠️  Неизвестных кабинетов: {len(unknown)}")
        for name in sorted(unknown):
            print(f"   - {name}")

    return enriched


def main_parse_raw():
    print("=== Парсинг расписания из самых свежих сырых CSV ===")

    # 1. Загружаем все свежие сырые листы
    raw_sheets: List[Sheet] = load_latest_raw_sheets()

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

    check_for_duplicates(all_lessons)

    # 4. Обогащаем информацию об учителях
    api_client = Session(server_url=settings.API_BASE_URL)
    try:
        print("\nЗагрузка списка учителей из API...")
        teacher_repo = TeacherRepository(api_client)
        teacher_repo.refresh()
    except Exception as e:
        print(f"⚠️  Не удалось загрузить учителей из API: {e}")
    else:
        print("Проверка учителей по базе...")
        all_lessons = mark_known_teachers(all_lessons, teacher_repo)

    # 5. Обогащаем информацию о кабинетах
    try:
        print("\nЗагрузка списка кабинетов из API...")
        classroom_repo = ClassroomRepository(api_client)
        classroom_repo.refresh()
    except Exception as e:
        print(f"⚠️  Не удалось загрузить кабинеты из API: {e}")
    else:
        print("Проверка кабинетов по базе...")
        all_lessons = mark_known_classrooms(all_lessons, classroom_repo)

    # 6. Сохраняем финальные файлы
    timestamp = datetime.now().strftime('%Y-%m-%d_%H-%M')

    lessons_filename = f"data/schedule_from_google_{timestamp}.csv"
    groups_filename = f"data/groups_from_google_{timestamp}.txt"

    fieldnames = ['date', 'lesson_number', 'part', 'subject', 'teacher', 'group',
                  'subgroup', 'classroom', 'raw_cell', 'sheet_name', 'notes', 'teacher_known', 'classroom_known']

    with open(lessons_filename, 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(all_lessons)

    with open(groups_filename, 'w', encoding='utf-8') as f:
        f.write('\n'.join(all_groups))

    print(f"\n✅ Парсинг завершён!")
    print(f"   Уроки:  {lessons_filename} ({len(all_lessons)} строк)")
    print(f"   Группы: {groups_filename} ({len(all_groups)} шт)")


if __name__ == '__main__':
    main_parse_raw()

import os
from pathlib import Path
from datetime import datetime
import csv
from typing import List

from check_for_duplicates import check_for_duplicates
from extract_groups import extract_groups_from_sheets
from extract_lessons import extract_lessons
from dto import Sheet

RAW_DIR = Path("data/raw_sheets")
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

    # 4. Сохраняем финальные файлы
    timestamp = datetime.now().strftime('%Y-%m-%d_%H-%M')

    lessons_filename = f"data/schedule_from_google_{timestamp}.csv"
    fieldnames = ['date', 'lesson_number', 'subject', 'teacher', 'group',
                  'subgroup', 'classroom', 'raw_cell', 'sheet_name', 'notes']

    with open(lessons_filename, 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(all_lessons)

    groups_filename = f"data/groups_from_google_{timestamp}.txt"
    with open(groups_filename, 'w', encoding='utf-8') as f:
        f.write('\n'.join(all_groups))

    print(f"\n✅ Парсинг завершён!")
    print(f"   Уроки:  {lessons_filename} ({len(all_lessons)} строк)")
    print(f"   Группы: {groups_filename} ({len(all_groups)} шт)")


if __name__ == '__main__':
    main_parse_raw()

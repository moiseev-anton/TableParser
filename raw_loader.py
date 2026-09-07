from datetime import datetime
import csv
from typing import List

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

    latest_ts = max(timestamps, key=lambda x: x[0])[0]
    return latest_ts


def load_latest_raw_sheets(parser_context=None) -> List[Sheet]:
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

    sheets: List[Sheet] = []

    for raw_path in settings.RAW_SHEETS_DIR.glob(f"raw_{latest_ts}_*.csv"):
        sheet_name = raw_path.stem.split('_', 3)[-1].replace('_', ' ')
        print(f"   Загрузка: {raw_path.name} → лист '{sheet_name}'")

        with open(raw_path, encoding='utf-8-sig') as f:
            reader = csv.reader(f)
            rows = list(reader)

        sheets.append(Sheet(name=sheet_name, rows=rows, parser_context=parser_context or {}))

    print(f"Загружено {len(sheets)} листов из сырых CSV")
    return sheets

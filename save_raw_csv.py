import csv
import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Tuple

from fetch import fetch_all_sheets


RAW_DIR = Path("data/raw_sheets")
HASH_STATE_FILE = Path("data/google_raw_sheets_hash.json")
RAW_DIR.mkdir(parents=True, exist_ok=True)


# def save_raw_csv(sheet_name: str, rows: list, timestamp: str):
#     """Сохраняет сырой CSV для одного листа — максимально близко к официальному экспорту"""
#     filename = f"raw_{timestamp}_{sheet_name.replace(' ', '_')}.csv"
#     filepath = DATA_DIR / filename
#
#     # Собираем все строки
#     csv_rows = []
#
#     for row in rows:
#         row_data = []
#         for cell in row.get('c', []):
#             if cell and isinstance(cell, dict):
#                 # Приоритет: 'f' (отформатированное значение), потом 'v'
#                 value = cell.get('f') or cell.get('v') or ''
#                 row_data.append(str(value).strip())
#             else:
#                 row_data.append('')
#         csv_rows.append(row_data)
#
#     # Записываем CSV
#     with open(filepath, 'w', newline='', encoding='utf-8-sig') as f:
#         writer = csv.writer(f)
#         writer.writerows(csv_rows)
#
#     print(f"   → Сырой CSV сохранён: {filepath.name} ({len(csv_rows)} строк)")
#     return filepath


def normalize_sheet_name(name: str) -> str:
    """Для безопасного имени файла"""
    return name.replace(" ", "_").replace("-", "_").lower()


def build_raw_csv_rows(rows: List[Dict]) -> List[List[str]]:
    """
    Формирует содержимое CSV в памяти для одного листа.
    Возвращает список списков (строки).
    """
    csv_rows = []
    for row in rows:
        row_data = []
        for cell in row.get('c', []):
            if cell and isinstance(cell, dict):
                # Приоритет: 'f' (отформатированное), потом 'v'
                value = cell.get('f') or cell.get('v') or ''
                row_data.append(str(value).strip())
            else:
                row_data.append('')
        csv_rows.append(row_data)
    return csv_rows


def save_raw_sheets_if_changed(all_sheets_data: List[Dict]) -> List[Path]:
    """
    Для каждого листа:
      - формирует сырой CSV в памяти
      - проверяет хеш
      - если изменился или нет предыдущей версии — сохраняет
      - обновляет общий json-состояние сразу после каждого сохранения

    Возвращает список сохранённых файлов (новых или предыдущих).
    """
    timestamp = datetime.now().strftime('%Y-%m-%d_%H-%M')

    # 1. Читаем текущее состояние
    state = {}
    if HASH_STATE_FILE.exists():
        try:
            with open(HASH_STATE_FILE, encoding='utf-8') as f:
                state = json.load(f)
        except Exception as e:
            print(f"Не удалось прочитать {HASH_STATE_FILE}: {e}")

    state.setdefault("sheets", {})

    saved_files = []

    for sheet in all_sheets_data:
        sheet_name = key = sheet['sheet']
        rows = sheet['rows']

        # 2. Формируем CSV в памяти
        csv_rows = build_raw_csv_rows(rows)

        # 3. Хеш (стабильный)
        csv_json = json.dumps(csv_rows, sort_keys=True, ensure_ascii=False)
        current_hash = hashlib.sha256(csv_json.encode('utf-8')).hexdigest()

        # 4. Предыдущее состояние
        prev_hash = None
        prev_filename = None
        if key in state["sheets"]:
            prev = state["sheets"][key]
            prev_hash = prev.get("hash")
            prev_filename = prev.get("filename")

        # 5. Нужно ли сохранять?
        if prev_hash == current_hash and prev_filename:
            prev_path = Path(prev_filename)
            if prev_path.exists():
                print(f"Лист '{sheet_name}'  НЕ изменился → {prev_filename}")
                continue
            else:
                print(f"Предыдущий файл {prev_filename} не найден → создаём новый")

        # 6. Сохраняем новый
        filename = f"raw_{timestamp}_{normalize_sheet_name(sheet_name)}.csv"
        filepath = RAW_DIR / filename

        with open(filepath, 'w', newline='', encoding='utf-8-sig') as f:
            writer = csv.writer(f)
            writer.writerows(csv_rows)

        print(f"Лист '{sheet_name}' → сохранён: {filename}")

        # 7. Обновляем состояние сразу
        state["sheets"][sheet_name] = {
            "hash": current_hash,
            "filename": str(filepath),
            "timestamp": timestamp,
            "row_count": len(csv_rows)
        }

        # Сохраняем json после каждого листа (защита от сбоев)
        with open(HASH_STATE_FILE, 'w', encoding='utf-8') as f:
            json.dump(state, f, ensure_ascii=False, indent=2)

        saved_files.append(filepath)

    return saved_files


SPREADSHEET_ID = "1QxI_sdewEffwRj1H2Nju4QN-KDjTDzqxPYyyl3fkWSo"

SHEETS = [
    {"name": "1 курс", "gid": 1292802479},
    {"name": "2 курс", "gid": 429948319},
    {"name": "3 курс", "gid": 637517473},
    {"name": "4-5 курс", "gid": 1161741316},
    {"name": "ДО ХАБ", "gid": 1612878444},
]


# ====================== ОСНОВНАЯ ФУНКЦИЯ ======================
def main():
    print("=== Запуск сбора сырых CSV листов ===")

    all_sheets_data = fetch_all_sheets(SPREADSHEET_ID, SHEETS)

    print("Сохранение сырых CSV...")
    saved_files = save_raw_sheets_if_changed(all_sheets_data)

    print(f"\n✅ Сбор завершён!")
    print(f"   Сохранено/обновлено сырых файлов: {len(saved_files)}")
    if saved_files:
        for f in saved_files:  # первые 3 для примера
            print(f"     {f.name}")
    else:
        print("   Все листы без изменений → ничего не сохранено.")

if __name__ == '__main__':
    main()
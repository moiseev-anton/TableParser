import hashlib
import json
from pathlib import Path
import csv
from typing import Tuple

LESSON_FILE_TEMPLATE = "data/schedule_from_google_{timestamp}.csv"
GROUP_FILE_TEMPLATE = "data/groups_from_google_{timestamp}.txt"

HASH_STATE_FILE = Path("data/google_schedule_hash.json")
DATA_DIR = Path("data")

def save_if_changed(
    all_lessons: list[dict],
    all_groups: list[str],
    timestamp: str
) -> Tuple[bool, str, str]:

    DATA_DIR.mkdir(exist_ok=True)

    # 1. Вычисляем хеш всех уроков (сортируем, чтобы порядок не влиял)
    lessons_sorted = sorted(all_lessons, key=lambda x: (
        x.get('date', ''), x.get('lesson_number', 0),
        x.get('group', ''), x.get('subgroup', 0)
    ))

    lessons_json = json.dumps(lessons_sorted, sort_keys=True, ensure_ascii=False)
    lessons_hash = hashlib.sha256(lessons_json.encode('utf-8')).hexdigest()

    # 2. Хеш групп (просто отсортированный список)
    groups_sorted = sorted(all_groups)
    groups_json = json.dumps(groups_sorted, sort_keys=True, ensure_ascii=False)
    groups_hash = hashlib.sha256(groups_json.encode('utf-8')).hexdigest()

    # 3. Читаем предыдущее состояние
    prev_lessons_hash = None
    prev_groups_hash = None
    prev_lessons_file = None
    prev_groups_file = None

    if HASH_STATE_FILE.exists():
        try:
            with open(HASH_STATE_FILE, encoding='utf-8') as f:
                state = json.load(f)
                prev_lessons_hash = state.get("lessons_hash")
                prev_groups_hash = state.get("groups_hash")
                prev_lessons_file = state.get("lessons_filename")
                prev_groups_file = state.get("groups_filename")
        except Exception as e:
            print(f"Предупреждение: не удалось прочитать {HASH_STATE_FILE}: {e}")

    lessons_changed = prev_lessons_hash != lessons_hash
    groups_changed = prev_groups_hash != groups_hash

    changed = lessons_changed or groups_changed

    if not changed and prev_lessons_file and prev_groups_file:
        p_lessons = Path(prev_lessons_file)
        p_groups = Path(prev_groups_file)
        if p_lessons.exists() and p_groups.exists():
            print(f"\nНи уроки, ни группы НЕ изменились.")
            print(f"   Уроки: {prev_lessons_file}")
            print(f"   Группы: {prev_groups_file}")
            print("Новые файлы НЕ созданы.")
            return False, str(p_lessons), str(p_groups)
        else:
            print("Предыдущие файлы не найдены → создаём новые.")


    # 5. Сохраняем новые файлы (оба всегда с одинаковым timestamp)
    lessons_filename = LESSON_FILE_TEMPLATE.format(timestamp=timestamp)
    groups_filename = GROUP_FILE_TEMPLATE.format(timestamp=timestamp)


    fieldnames = ['date', 'lesson_number', 'subject', 'teacher', 'group',
                  'subgroup', 'classroom', 'raw_cell', 'sheet_name', 'notes']

    with open(lessons_filename, 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(all_lessons)

    with open(groups_filename, 'w', encoding='utf-8') as f:
        f.write('\n'.join(all_groups))

    # 6. Обновляем состояние
    state = {
        "lessons_hash": lessons_hash,
        "groups_hash": groups_hash,
        "lessons_filename": lessons_filename,
        "groups_filename": groups_filename,
        "timestamp": timestamp,
        "lessons_count": len(all_lessons),
        "groups_count": len(all_groups),
    }

    with open(HASH_STATE_FILE, 'w', encoding='utf-8') as f:
        json.dump(state, f, ensure_ascii=False, indent=2)

    print(f"Хеш и состояние сохранены в {HASH_STATE_FILE}")

    return True, lessons_filename, groups_filename


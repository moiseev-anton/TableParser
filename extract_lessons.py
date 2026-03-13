from parsers import parse_date_str, parse_lesson_cell, remap_group_name
from dto import Sheet

def extract_lessons(sheet: Sheet) -> list[dict]:
    """
    Парсит уроки из сырых CSV-строк (список списков).
    rows[0] — обычно заголовки или пусто
    rows[1] — названия групп (начиная с индекса 2)
    rows[2:] — строки с датой, номером урока и занятиями
    """
    rows = sheet.rows
    if len(rows) < 3:
        print(f"Лист '{sheet.name}': слишком мало строк ({len(rows)})")
        return []

    # === 1. Формируем список групп один раз ===
    # Берём вторую строку (индекс 1), начиная с колонки 2
    groups = []
    for col in range(2, len(rows[1])):
        original = str(rows[1][col]).strip()
        remapped = remap_group_name(original, sheet.name) if original else ""
        groups.append(remapped)

    if not any(groups):  # все группы пустые
        print(f"Лист '{sheet.name}': не найдены группы в строке 1")
        return []

    output = []
    i = 2  # # строки данных начинаются с третьей строки (индекс 2)
    current_date = None
    seen_lesson_nums = set()

    while i < len(rows):
        row = rows[i]
        if len(row) < 2:
            i += 1
            continue

        # === Дата — первая колонка ===
        date_str = str(row[0]).strip()
        parsed_date = parse_date_str(date_str)
        if parsed_date:
            current_date = parsed_date
            seen_lesson_nums = set()  # сброс при новой дате

        # === Номер урока — вторая колонка ===
        lesson_str = str(row[1]).strip()
        lesson_num = None
        if lesson_str.isdigit():
            lesson_num = int(lesson_str)
        elif lesson_str.replace('.', '', 1).isdigit():
            try:
                lesson_num = int(float(lesson_str))
            except ValueError:
                pass

        if current_date and lesson_num is not None:
            # Проверка на дубликат номера урока для текущей даты
            if lesson_num in seen_lesson_nums:
                print(
                    f"Предупреждение: Дубликат номера урока {lesson_num} "
                    f"для даты {current_date} в строке {i+1}. Пропуск."
                )
                current_date = None
                i += 1
                continue

            seen_lesson_nums.add(lesson_num)

            # Перебираем группы (столбцы начиная с 2)
            for col, group in enumerate(groups, start=2):
                if not group:
                    continue

                raw = str(row[col]).strip()
                if not raw or raw in {'', ' ', '-', 'None'}:
                    continue

                parsed_lessons = parse_lesson_cell(raw)
                for p in parsed_lessons:
                    notes = 'multiple teachers' if len(parsed_lessons) > 1 else ''
                    output.append({
                        'date': current_date,
                        'lesson_number': lesson_num,
                        'subject': p['subject'],
                        'teacher': p['teacher'],
                        'group': group,
                        'subgroup': p['subgroup'],
                        'classroom': p['classroom'],
                        'raw_cell': raw,
                        'sheet_name': sheet.name,
                        'notes': notes
                    })

        else:
            print(f"Предупреждение: Строка {i + 1} пропущена из-за отсутствия даты или номера урока")
        i += 1

    return output
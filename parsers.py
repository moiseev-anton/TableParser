import re
from datetime import datetime


SWAP_TEACHERS = {
    "Галуцких А.": "Галуцких А.И.",
    "Гродов А.В.": "Городов А.В.",
    "Городов.А.В.": "Городов А.В.",
    "Романенко Т.Ю.": "Романенко Т.В.",
    "Сильченко О.Н.": "Сильченко О.В.",
    "Шаблицкая Д.А.": "Шаблицкая Д.В.",
    "Кафтан": "Кафтан П.Н.",
    "Лебеденко А.А.": "Лебеденко А.В.",
    "Кновалова Ю.Б.": "Коновалова Ю.Б.",
    "Серндюкова Н.А.": "Сердюкова Н.А.",
    "Соровкина Г.И.": "Сорокина Г.И.",
    "Стеблянская А.": "Стеблянская А.И.",
    "Феокистова В.Н.": "Феоктистова В.Н.",
    "Подпрунина И.В.": "Подпругина И.В.",
    "Ладыгина": "Ладыгина О.В.",
    "Анциферов": "Анциферов А.Н.",
    "Романенко М.В.": "Романенко Т.В.",
    "Чепурная М.С.": "Чепурная М.Н.",
    "Спицын Р.": "Спицын Р.В.",
    "Гонтаоь Т.Л.": "Гонтарь Т.Л.",
    "Баромыченко В.В.": "Баромыченко В.А.",
    "Тимофеев": "Тимофеев М.Н.",
    "Савченко": "Савченко В.А."
}


TEACHER_EXCLUDE = {
    "история р",
    "тестирование ис",
    "тестирование"
}


SWAP_SUBJECTS = {
    "Иностраннвй язык в ПД": "Иностранный язык в ПД",
    "Инострaнный язык": "Иностранный язык",
    "Обществозание": "Обществознание",
    "Обзествознание": "Обществознание",
    "Физическaя культура": "Физическая культура",
    "Введ. в пр.": "Введение в программирование",
    "Ин. яз в ПД": "Иностранный язык в ПД",
    "Ин. яз. в ПД": "Иностранный язык в ПД",
    "Инженерная нрафика": "Инженерная графика",
    "ПП.05. Призводственная практика": "ПП.05 Производственная практика",
    "ПП.05 Призводственная практика": "ПП.05 Производственная практика",
    "ПП.06. Призводственная практика": "ПП.06 Производственная практика",
    "ПП.04 Призводственная практика": "ПП.04 Производственная практика",
    "ПП.03 Призводственная практика": "ПП.03 Производственная практика",
    "ПП.01. Призводственная практика": "ПП.01 Производственная практика",
    "ПП.02 Призводственная практика": "ПП.02 Производственная практика",
    "ПП.08 Призводственная практика": "ПП.08 Производственная практика",
    "Кл. час": "Классный час",
    "Инж. и комп. граф.": "Инженер. и комп. графика",
    "Основные принципы UX": "Основные принципы UX/UI для фронтенд-разработки",
    "Основы предпринимательства.": "Основы предпринимательства",
    "Введение в программирование.": "Введение в программирование",
    "Основы предпр.": "Основы предпринимательства",
    "МДК.02.01 Технология ремонта теплотехнического оборудования и оборудования систем тепло- и топливоснабжения Кравченко В. А.": "МДК.02.01 Технология ремонта теплотехнического оборудования и оборудования систем тепло- и топливоснабжения",
    "Иностранный язык впрофессиональной деятельности": "Иностранный язык в профессиональной деятельности",
}


GROUP_NAME_REMAP = {
    # Ключ — оригинальное название группы из заголовка
    # Если группы нет в словаре — добавляем суффикс "-ДОП" только для листа "ДО ХАБ"
    "11 ДЗ": "11 ДЗ-ДОП",
    "11 БС": "11 БС-ДОП",
    "13 ИСиП-П": "13 ИСИП-ДОП",
    "11 ИСиП-В": "11 ИСИП-ДОП",
    "12 ИСиП-П": "12 ИСИП-ДОП",

}


TEACHER_RE = re.compile(
    r'([А-ЯЁ][а-яё\-]+(?:[\s\.]+[А-ЯЁа-яё]\.?\s?[А-ЯЁа-яё]?\.?)?)\s*$'
)


# ====================== ПАРСЕР ======================
def parse_date_str(text: str) -> str | None:
    """Только цифры dd.mm → всегда 2026 год"""
    if not text:
        return None
    text = str(text).strip()
    # Ищем dd.mm (год игнорируем полностью)
    match = re.search(r'(\d{1,2})\.(\d{2})(?:\.\d{2,4})?', text)
    if not match:
        return None
    try:
        day = int(match.group(1))
        month = int(match.group(2))
        dt = datetime(2026, month, day)
        return dt.strftime('%Y-%m-%d')
    except ValueError:
        return None



def remap_group_name(group: str, sheet_name: str) -> str:
    """
    Применяет правила переименования группы в зависимости от листа.

    Порядок приоритета:
    1. Точная подмена из словаря GROUP_NAME_REMAP
    2. Если лист == "ДО ХАБ" → добавляем суффикс "-ДОП"
    3. В остальных случаях — оставляем как есть
    """
    group = group.strip()

    if sheet_name == "до хаб" and group != "None":
        if group in GROUP_NAME_REMAP:
            return GROUP_NAME_REMAP[group]
        return f"{group}-ДОП"

    return group


def normalize_teacher(raw: str) -> str | None:
    if not raw:
        return None

    text = str(raw).strip()
    text = text.replace("ё", "е").replace("Ё", "Е")
    text = re.sub(r'\s+', ' ', text)
    text = re.sub(r'\.+', '.', text)

    # Специальная обработка "Иванов.И.И." → "Иванов И.И."
    text = re.sub(r'([А-ЯЁ][а-яё\-]+)\.([А-ЯЁ])', r'\1 \2.', text)

    # фамилия + хвост
    match = re.match(r'([А-ЯA-Z][а-яa-z\-]+)\s*(.*)', text)
    if not match:
        return None

    surname_raw = match.group(1)
    rest = match.group(2).upper()

    # нормализация фамилии (с учётом дефиса)
    surname = '-'.join(part.capitalize() for part in surname_raw.split('-'))

    # извлекаем инициалы
    initials = re.findall(r'[А-ЯA-Z]', rest.upper())

    if len(initials) == 0:
        return surname

    if len(initials) == 1:
        return f"{surname} {initials[0]}."

    # два и более
    return f"{surname} {initials[0]}.{initials[1]}."


def parse_lesson_cell(raw: str):
    if not raw or raw.strip() in {'', ' ', '-', 'None'}:
        return []

    # Предварительная очистка
    raw = re.sub(r'\.+', '.', raw)
    raw = re.sub(r'\s*\(СР\)\s*', ' ', raw, flags=re.IGNORECASE)
    # Убираем множественные круглые скобки → оставляем ровно одну пару
    raw = re.sub(r'\(+', '(', raw)
    raw = re.sub(r'\)+', ')', raw)
    raw = raw.strip(" /")

    # Разбиваем по /
    sub_parts = [p.strip() for p in re.split(r'\s*/\s*', raw)]

    # Fallback: если нет /, но два преподавателя — разбиваем по второй фамилии
    if len(sub_parts) == 1:
        teacher_matches = list(re.finditer(r'[А-ЯЁ][а-яё\-]+\s+[А-ЯЁ]\.?\s?[А-ЯЁ]?\.?', sub_parts[0]))

        # ПРОВЕРКА ЗНАЧЕНИЙ ПО КОТОРЫМ ДЕЛИТСЯ СТРОКА
        for v in {}: # <- сюда надо добавить начало интересующей строки
            if raw.startswith(v):
                for m in teacher_matches:
                    print(f"\'{m.group(0).strip().lower()}\'")

        valid_matches = [
            m for m in teacher_matches
            if m.group(0).strip().lower() not in TEACHER_EXCLUDE
        ]

        if len(valid_matches) >= 2:
            split_pos = teacher_matches[1].start()
            sub_parts = [sub_parts[0][:split_pos].strip(), sub_parts[0][split_pos:].strip()]

    is_split = len(sub_parts) > 1
    parsed = []
    main_subject = None

    for idx, part in enumerate(sub_parts):
        part = part.strip()

        # Определяем subgroup
        sub_match = re.search(r'\((\d+)п\)', part)
        explicit_sub = int(sub_match.group(1)) if sub_match else None

        if explicit_sub is not None:
            subgroup = explicit_sub
        elif is_split:
            subgroup = idx + 1
        else:
            subgroup = 0

        content = part

        # ────────────────────────────────────────────────
        # Блок извлечения кабинета — улучшенный
        # ────────────────────────────────────────────────
        classroom = None
        matches = list(re.finditer(r'\(([^)]*?)\)', content))
        if matches:
            last = matches[-1]
            inside = last.group(1).strip()
            after = content[last.end():].strip()

            if not after:  # после последних скобок ничего нет
                inside_lower = inside.lower()

                # Список исключений (не кабинеты)
                non_classroom_keywords = {
                    'ср', 'консультац', 'консультация', 'по отраслям', 'по группам',
                    'лаб', 'практика', 'экзамен', 'зачёт', 'самостоятельная',
                    'дистанционно', 'онлайн', 'оффлайн', 'самост', 'дист', 'онл'
                }

                is_subgroup = re.fullmatch(r'\dп?', inside_lower) is not None

                if not any(k in inside_lower for k in non_classroom_keywords) and not is_subgroup:
                    # Убираем приставку "ауд.", "ауд", "ауд " и т.п.
                    cleaned_inside = re.sub(r'^(ауд\.?|ауд)\s*', '', inside, flags=re.IGNORECASE).strip()
                    classroom = cleaned_inside if cleaned_inside else inside
                    content = content[:last.start()].rstrip()

        # ────────────────────────────────────────────────
        # Удаляем все (1п), (2п) и т.п. из оставшегося content
        content = re.sub(r'\s*\(\d ?п?\)\s*', ' ', content)

        # ────────────────────────────────────────────────
        # Учитель — последняя фамилия + инициалы
        teacher_match = re.search(
            r'([А-ЯЁ][а-яё\-]+(?:[.\s]*[А-ЯЁа-яё]\.?\s?[А-ЯЁа-яё]?\.?)?)\s*$',
            content.strip()
        )
        if teacher_match:
            raw_teacher = teacher_match.group(1).strip()
            subject_part = content[:teacher_match.start()].strip()
            teacher = normalize_teacher(raw_teacher)  # твоя функция нормализации
        else:
            subject_part = content.strip()
            teacher = None

        # Чистка subject
        subject_part = re.sub(r'\s+', ' ', subject_part).strip()
        if not subject_part:
            subject_part = None

        # main_subject берём строго из первой части
        if idx == 0:
            main_subject = subject_part

        final_subject = main_subject if is_split and idx > 0 else subject_part

        if teacher:
            teacher = SWAP_TEACHERS.get(teacher, teacher)

        if final_subject:
            final_subject = SWAP_SUBJECTS.get(final_subject, final_subject)

        parsed.append({
            'subject': final_subject,
            'teacher': teacher,
            'classroom': classroom,
            'subgroup': subgroup
        })

    return parsed


# def process_sheet(sheet_name: str, rows: list) -> list:
#     if len(rows) < 3:
#         return []
#
#     # группы — вторая строка
#     groups = []
#     for cell in rows[1].get('c', [])[2:]:
#         if cell and isinstance(cell, dict) and 'v' in cell:
#             original = str(cell['v']).strip()
#             if original:
#                 remapped = remap_group_name(original, sheet_name)
#                 groups.append(remapped)
#
#     output = []
#     i = 0
#     current_date = None
#     seen_lesson_nums = set()  # Множество для отслеживания номеров уроков по текущей дате
#
#     while i < len(rows):
#         row = rows[i]
#         c = row.get('c', [])
#         if not c or len(c) < 2:
#             i += 1
#             continue
#
#         # Дата в первой колонке (только цифры dd.mm)
#         if c[0] and isinstance(c[0], dict) and 'v' in c[0]:
#             parsed_date = parse_date_str(c[0]['v'])
#             if parsed_date:
#                 current_date = parsed_date
#                 seen_lesson_nums = set()  # Сброс множества при новой дате
#
#         # Номер урока во второй колонке
#         if current_date:
#             lesson_cell = c[1]
#             if lesson_cell and isinstance(lesson_cell, dict) and 'v' in lesson_cell:
#                 v = lesson_cell['v']
#                 if isinstance(v, (int, float)):
#                     lesson_num = int(v)
#                 elif isinstance(v, str) and v.strip().isdigit():
#                     lesson_num = int(v.strip())
#                 else:
#                     lesson_num = None
#
#                 if lesson_num is not None:
#                     # Проверка на дубликат номера урока для текущей даты
#                     if lesson_num in seen_lesson_nums:
#                         print(f"Предупреждение: Обнаружен дубликат номера урока {lesson_num} для даты {current_date}. Строка {i} пропущена.")
#                         current_date = None  # Сброс даты
#                         i += 1
#                         continue
#
#                     seen_lesson_nums.add(lesson_num)  # Добавляем номер в множество
#
#                     for g_idx, group in enumerate(groups):
#                         col = 2 + g_idx
#                         if col >= len(c):
#                             continue
#                         cell = c[col]
#                         if cell and isinstance(cell, dict) and 'v' in cell:
#                             raw = str(cell['v']).strip()
#                             if raw and raw not in {'', ' ', '-', 'None'}:
#                                 parsed_lessons = parse_lesson_cell(raw)
#                                 for p in parsed_lessons:
#                                     notes = 'multiple teachers' if len(parsed_lessons) > 1 else ''
#                                     output.append({
#                                         'date': current_date,
#                                         'lesson_number': lesson_num,
#                                         'subject': p['subject'],
#                                         'teacher': p['teacher'],
#                                         'group': group,
#                                         'subgroup': p['subgroup'],
#                                         'classroom': p['classroom'],
#                                         'raw_cell': raw,
#                                         'sheet_name': sheet_name,
#                                         'notes': notes
#                                     })
#         elif i > 1:
#             print(f"Предупреждение: Строка {i} пропущена из-за отсутствия даты или номера урока.")
#
#         i += 1
#     return output


# def extract_all_groups_from_sheets(all_sheets_data: list) -> list:
#     """Извлекает ВСЕ группы из заголовков с учётом переименования"""
#     all_groups = set()
#
#     for sheet in all_sheets_data:
#         rows = sheet['rows']
#         sheet_name = sheet['sheet']
#         if len(rows) < 2:
#             continue
#
#         header_row = rows[1].get('c', [])
#         for cell in header_row[2:]:
#             if cell and isinstance(cell, dict) and 'v' in cell:
#                 original = str(cell['v']).strip()
#                 if original:
#                     remapped = remap_group_name(original, sheet_name)
#                     all_groups.add(remapped)
#
#     all_groups.discard("None")
#     return sorted(all_groups)

import re
import string
from datetime import datetime
from typing import Optional

from config.loader import load_yaml
from config.settings import settings
from lesson_annotations import extract_annotations, extract_unbracketed_classroom, mask_annotation_candidates


_raw_swaps = load_yaml(settings.SWAPS_FILE, default={})
_raw_excludes = load_yaml(settings.EXCLUDES_FILE, default={})

TEACHER_SWAPS = _raw_swaps.get("teachers", {})
SUBJECTS_SWAPS = _raw_swaps.get("subjects", {})
GROUP_SWAPS = _raw_swaps.get("groups", {})

TEACHER_EXCLUDE = set(str(x).strip().lower() for x in _raw_excludes.get("teachers", []))
CLASSROOM_EXCLUDE = set(str(x).strip().lower() for x in _raw_excludes.get("classrooms", []))


TEACHER_RE = re.compile(
    r'([А-ЯЁ][а-яё\-]+(?:[\s\.]+[А-ЯЁа-яё]\.?\s?[А-ЯЁа-яё]?\.?)?)\s*$'
)

CLASSROOM_STIP_CHARS = string.whitespace + string.punctuation
SUBGROUP_RE = re.compile(r'\(\s*(\d+)\s*п\s*\)', re.IGNORECASE)
HOUR_RE = re.compile(
    r'\(\s*(?:(СР|Самостоятельная\s+работа)\s+)?1\s*ч\.?\s*\)',
    re.IGNORECASE,
)


def split_lesson_parts(raw: str, protected_subjects=()) -> list[str]:
    """Split separators, keeping slashes inside words such as UX/UI."""
    protected = []
    for subject in protected_subjects:
        if '/' in subject:
            pattern = r'(?<!\w)' + r'\s*/\s*'.join(re.escape(p.strip()) for p in subject.split('/')) + r'(?!\w)'
            protected.extend((m.start(), m.end()) for m in re.finditer(pattern, raw, re.IGNORECASE))
    boundaries = [m.start() for m in re.finditer('/', raw)
                  if not any(start <= m.start() < end for start, end in protected)
                  if not (m.start() > 0 and m.end() < len(raw)
                          and raw[m.start() - 1].isalpha()
                          and raw[m.end()].isalpha())]
    starts = [0] + [position + 1 for position in boundaries]
    ends = boundaries + [len(raw)]
    return [raw[start:end].strip() for start, end in zip(starts, ends)]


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



def remap_group_name(raw: Optional[object], sheet_name: str) -> Optional[str]:
    """
    Нормализует значение ячейки с названием группы.

    - Если ячейка пустая или явно содержит строку "None" → возвращает None
    - Для листа "до хаб" выполняет сопоставление по GROUP_NAME_REMAP, если нет точного соответствия - добавляет суффикс "-ДОП"

    Принимает исходное значение (может быть None) и возвращает либо строку,
    либо None — чтобы избежать нежелательного преобразования None -> 'None'.
    """
    if raw is None:
        return None

    group = str(raw).strip()
    if not group or group.lower() in ('none', 'null', 'нет', '-'):
        return None

    if sheet_name.strip().lower() == 'до хаб':
        return GROUP_SWAPS.get(group, f"{group}-ДОП")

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


def parse_lesson_cell(raw: str, *, known_subjects=(), known_classrooms=()):
    if not raw or raw.strip() in {'', ' ', '-', 'None'}:
        return []

    # Предварительная очистка
    raw = re.sub(r'\.+', '.', raw)
    # Убираем множественные круглые скобки → оставляем ровно одну пару
    raw = re.sub(r'\(+', '(', raw)
    raw = re.sub(r'\)+', ')', raw)
    raw = raw.strip(" /")

    # Разбиваем по /
    sub_parts = split_lesson_parts(raw, SUBJECTS_SWAPS.values())

    # Fallback: если нет /, но два преподавателя — разбиваем по второй фамилии
    if len(sub_parts) == 1:
        teacher_matches = list(re.finditer(r'[А-ЯЁ][а-яё\-]+\s+[А-ЯЁ]\.?\s?[А-ЯЁ]?\.?',
                                           mask_annotation_candidates(sub_parts[0])))

        valid_matches = [
            m for m in teacher_matches
            if m.group(0).strip().lower() not in TEACHER_EXCLUDE
        ]

        if len(valid_matches) >= 2:
            split_pos = valid_matches[1].start()
            sub_parts = [sub_parts[0][:split_pos].strip(), sub_parts[0][split_pos:].strip()]

    parsed = []
    main_subject = None
    main_annotations = []
    time_part = 0

    for part in sub_parts:
        part = part.strip()

        # Определяем subgroup
        sub_match = SUBGROUP_RE.search(part)
        explicit_sub = int(sub_match.group(1)) if sub_match else None
        content, annotations, diagnostics = extract_annotations(part, known_subjects=known_subjects)
        self_study_hour = any(a['kind'] == 'self_study' and a.get('duration_hours') == 1 for a in annotations)
        if HOUR_RE.search(part) or self_study_hour:
            time_part += 1
        if any(a.get('duration_hours') for a in annotations if a['kind'] != 'self_study'):
            diagnostics.append('annotation_duration_needs_review')
        # Remove structural markers before looking for a trailing classroom.
        content = HOUR_RE.sub(' ', content)
        content = SUBGROUP_RE.sub(' ', content).strip()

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

                is_subgroup = re.fullmatch(r'\dп?', inside_lower) is not None

                if not any(k in inside_lower for k in CLASSROOM_EXCLUDE) and not is_subgroup:
                    # Убираем приставку "ауд.", "ауд", "ауд " и т.п.
                    cleaned_inside = re.sub(r'^(ауд\.?|ауд)\s*', '', inside, flags=re.IGNORECASE)
                    cleaned_inside = cleaned_inside.strip(CLASSROOM_STIP_CHARS)
                    classroom = cleaned_inside if cleaned_inside else inside

                    content = content[:last.start()].rstrip()

        if classroom is None:
            content, classroom, room_diagnostics = extract_unbracketed_classroom(content, known_classrooms)
            diagnostics.extend(room_diagnostics)
        if '(' in content or ')' in content:
            diagnostics.append('unresolved_parenthesis')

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

        # Inherit only when a continuation does not name its own subject.
        if subject_part:
            main_subject = subject_part
            main_annotations = annotations
        elif not annotations:
            annotations = [dict(a) for a in main_annotations]
        final_subject = subject_part or main_subject

        if teacher:
            teacher = TEACHER_SWAPS.get(teacher, teacher)

        if final_subject:
            final_subject = SUBJECTS_SWAPS.get(final_subject, final_subject)

        parsed.append({
            'subject': final_subject,
            'teacher': teacher,
            'classroom': classroom,
            'subgroup': explicit_sub,
            'part': time_part,
            'annotations': annotations,
            'diagnostics': list(dict.fromkeys(diagnostics)),
        })

    # Unmarked continuations within a time part are simultaneous subgroups.
    for part_number in dict.fromkeys(p['part'] for p in parsed):
        simultaneous = [p for p in parsed if p['part'] == part_number]
        used = {p['subgroup'] for p in simultaneous if p['subgroup'] is not None}
        next_subgroup = 1
        for p in simultaneous:
            if p['subgroup'] is None:
                if len(simultaneous) == 1:
                    p['subgroup'] = 0
                else:
                    while next_subgroup in used:
                        next_subgroup += 1
                    p['subgroup'] = next_subgroup
                    used.add(next_subgroup)

    return parsed

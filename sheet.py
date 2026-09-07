from collections import defaultdict
from dataclasses import dataclass, field
from functools import cached_property
from typing import List, Optional

from parsers import parse_date_str, parse_lesson_cell, remap_group_name


@dataclass
class Sheet:
    name: str
    rows: List[List[str]]
    parser_context: dict = field(default_factory=dict)

    @cached_property
    def group_row(self) -> List[Optional[str]]:
        """
        Извлекает нормализованные названия групп из второй строки (индекс 1), начиная с колонки 2.
        Для пустых ячеек возвращаем None — это позволяет сохранять позицию колонки
        и при этом иметь явный признак отсутствия группы.
        """
        if len(self.rows) < 2:
            return []

        header_row = self.rows[1]
        groups: List[Optional[str]] = []
        for cell in header_row[2:]:
            remapped = remap_group_name(cell, self.name)
            groups.append(remapped)

        return groups

    @cached_property
    def groups(self) -> set[str]:
        """Извлекает ВСЕ непустые группы из заголовков сырых CSV"""
        return {g for g in self.group_row if g}

    @cached_property
    def has_min_rows(self) -> bool:
        return len(self.rows) >= 3

    @cached_property
    def validation_errors(self) -> List[str]:
        errors: List[str] = []
        if not self.has_min_rows:
            errors.append(f"too few rows: {len(self.rows)}")
        if not any(self.group_row):
            errors.append("no groups found in header row")
        return errors

    @cached_property
    def is_valid_structure(self) -> bool:
        return len(self.validation_errors) == 0

    @cached_property
    def lessons(self) -> list[dict]:
        """
        Парсит уроки из сырых CSV-строк (список списков).
        rows[0] — обычно заголовки или пусто
        rows[1] — названия групп (начиная с индекса 2)
        rows[2:] — строки с датой, номером урока и занятиями
        """
        if not self.is_valid_structure:
            print(f"Лист '{self.name}': некорректная структура: {self.validation_errors}")
            return []

        output = []
        current_date = None
        seen_by_date = defaultdict(set)

        # Перебираем строки страницы (начиная с 2)
        for i, row in enumerate(self.rows[2:], start=3):  # строки данных начинаются с третьей строки (индекс 2)
            if len(row) < 2:
                continue

            # === Дата — первая колонка ===
            date_str = str(row[0]).strip()
            parsed_date = parse_date_str(date_str)
            if parsed_date:
                current_date = parsed_date

            if not current_date:
                print(f"Warning: Строка {i} пропущена из-за некорректной даты '{date_str}'")
                continue

            # === Номер урока — вторая колонка ===
            lesson_raw = row[1]
            try:
                lesson_num = int(float(lesson_raw))
            except (TypeError, ValueError):
                print(f"Warning: Ячейка \'{lesson_raw}\' не распознана как номер урока. Строка {i} пропущена.")
                continue

            # Проверка на дубликат номера урока для текущей даты
            if lesson_num in seen_by_date[current_date]:
                print(
                    f"Warning: Дубликат номера урока \'{lesson_num}\' "
                    f"для даты {current_date}. Строка {i} пропущена."
                )
                current_date = None
                continue

            seen_by_date[current_date].add(lesson_num)

            # Перебираем строку групп (колонки начиная с 2)
            for col, group in enumerate(self.group_row, start=2):
                if group is None:
                    continue

                cell_raw = row[col] if col < len(row) else None
                if cell_raw is None:
                    continue
                raw = str(cell_raw).strip()
                if not raw or raw in {'', ' ', '-', 'None'}:
                    continue

                try:
                    parsed_lessons = parse_lesson_cell(raw, **self.parser_context)
                except Exception as error:
                    parsed_lessons = [{'subject': None, 'teacher': None, 'classroom': None,
                                       'subgroup': 0, 'part': 0,
                                       'diagnostics': ['parser_error:' + type(error).__name__]}]
                if not parsed_lessons:
                    parsed_lessons = [{'subject': None, 'teacher': None, 'classroom': None,
                                       'subgroup': 0, 'part': 0, 'diagnostics': ['empty_parse']}]
                for p in parsed_lessons:
                    output.append({
                        'date': current_date,
                        'lesson_number': lesson_num,
                        'part': p.get('part', 0),
                        'subject': p['subject'],
                        'teacher': p['teacher'],
                        'group': group,
                        'subgroup': p['subgroup'],
                        'classroom': p['classroom'],
                        'raw_cell': raw,
                        'sheet_name': self.name,
                        'annotations': p.get('annotations', []),
                        'diagnostics': p.get('diagnostics', []),
                        'notes': ('sequential parts' if any(x.get('part', 0) for x in parsed_lessons)
                                  else 'multiple teachers' if len(parsed_lessons) > 1 else ''),
                    })

        return output

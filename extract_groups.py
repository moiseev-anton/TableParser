from typing import List
from dto import Sheet

from parsers import remap_group_name


def extract_groups_from_sheets(raw_sheets: List[Sheet]) -> list[str]:
    """Извлекает ВСЕ группы из заголовков сырых CSV"""
    all_groups = set()

    for sheet in raw_sheets:
        if len(sheet.rows) < 2:
            continue

        # Вторая строка — заголовки групп (начиная с колонки 2)
        header_row = sheet.rows[1]
        for col in range(2, len(header_row)):
            original = str(header_row[col]).strip()
            if original:
                remapped = remap_group_name(original, sheet.name)
                all_groups.add(remapped)

    all_groups.discard("None")
    return sorted(all_groups)
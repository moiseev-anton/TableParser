"""Formatting-only handling of full surname + two initials, without typo guessing."""

import re


FULL_NAME = re.compile(r'([А-ЯЁа-яёA-Za-z]+(?:-[А-ЯЁа-яёA-Za-z]+)*)\s+([А-ЯЁа-яёA-Za-z])\s*\.\s*([А-ЯЁа-яёA-Za-z])\.?')


def full_name_key(text):
    match = FULL_NAME.fullmatch((text or '').strip())
    return tuple(p.casefold() for p in match.groups()) if match else None


def full_name_occurrences(raw, value):
    key = full_name_key(value)
    if key is None:
        return []
    return [(m.start(), m.end()) for m in FULL_NAME.finditer(raw)
            if (m.start() == 0 or not raw[m.start()-1].isalnum())
            and (m.end() == len(raw) or not raw[m.end()].isalnum())
            and tuple(p.casefold() for p in m.groups()) == key]


def same_name_span(raw, left, right):
    """Same location and letters; only trailing dots/space may differ in bounds."""
    if left['start'] != right['start']:
        return False
    for span in (left, right):
        if not 0 <= span['start'] < span['end'] <= len(raw) or raw[span['start']:span['end']] != span['text']:
            return False
    key = full_name_key(left['text'].rstrip('. '))
    if key is None or key != full_name_key(right['text'].rstrip('. ')):
        return False
    return all(c in '. ' for c in raw[min(left['end'],right['end']):max(left['end'],right['end'])])

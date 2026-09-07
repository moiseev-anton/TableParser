"""Conservative extraction of known lesson annotations; unknown text is retained."""

import re


# Long phrases precede short ones. Typos here are observed archive spellings,
# not unrestricted fuzzy replacement of arbitrary subject words.
LABELS = [
    (r'Конс(?:уль|уь|ль)тация\s+перед\s+(?:экзаменом|эзаменом|Экзамен)', 'consultation', 'Консультация'),
    (r'Комплексный\s+экзамен', 'comprehensive_exam', 'Комплексный экзамен'),
    (r'Дифференцированный\s+зач[её]т', 'graded_credit', 'Дифференцированный зачёт'),
    (r'Самостоят(?:ельная|еьная|ельня)\s+работа|СР', 'self_study', 'Самостоятельная работа'),
    (r'Конс(?:уль|уь|ль)тация', 'consultation', 'Консультация'),
    (r'Экзамен', 'exam', 'Экзамен'),
    (r'Зач[её]т', 'credit', 'Зачёт'),
]
PATTERN = re.compile(
    r'(?P<open>\(\s*)?(?<!\w)(?P<label>' +
    '|'.join(f'(?:{pattern})' for pattern, _, _ in LABELS) +
    r')(?!\w)(?:\s+(?P<hours>\d+\s*ч\.?)(?!\w))?(?P<close>\s*\))?', re.IGNORECASE)
TEACHER_START = re.compile(r'^[А-ЯЁ][а-яё-]+\s*[. ]\s*[А-ЯЁ]\.', re.UNICODE)
TEACHER_END = re.compile(r'\s+[А-ЯЁ][а-яё-]+\s+[А-ЯЁ]\.\s*[А-ЯЁ]?\.?\s*$')


def subject_key(text):
    return re.sub(r'\s+', ' ', text).strip().casefold().replace('ё', 'е')


def mask_annotation_candidates(text):
    """Keep character offsets while preventing note words from becoming surnames."""
    return PATTERN.sub(lambda m: ' ' * len(m.group()), text)


def extract_annotations(text, *, known_subjects=()):
    """Return cleaned text, annotations and diagnostics.

    Missing both brackets requires an independently known subject prefix.
    Unknown bracket text is never promoted to an annotation.
    """
    known = {subject_key(value) for value in known_subjects}
    annotations, diagnostics, edits = [], [], []
    for match in PATTERN.finditer(text):
        prefix, suffix = text[:match.start()].rstrip(), text[match.end():].lstrip()
        opened, closed = bool(match['open']), bool(match['close'])
        # Do not extract a word embedded in a longer, unknown parenthesis.
        nested_in_other = prefix.rfind('(') > prefix.rfind(')')
        accepted = not nested_in_other
        if opened and not closed:
            accepted = accepted and (not suffix or suffix.startswith('(') or bool(TEACHER_START.match(suffix)))
        elif not opened and not closed:
            base = TEACHER_END.sub('', prefix).strip()
            accepted = accepted and subject_key(base) in known
            accepted = accepted and (not suffix or suffix.startswith('(') or bool(TEACHER_START.match(suffix)))
        if not accepted:
            diagnostics.append('ambiguous_annotation')
            continue
        kind, title = next((kind, title) for pattern, kind, title in LABELS
                           if re.fullmatch(pattern, match['label'], re.IGNORECASE))
        annotation = {'kind': kind, 'text': title, 'raw': match.group().strip()}
        if match['hours']:
            annotation['duration_hours'] = int(re.search(r'\d+', match['hours']).group())
        annotations.append(annotation)
        if not (opened and closed):
            diagnostics.append('annotation_brackets_recovered')
        edits.append((match.start(), match.end()))
    for start, end in reversed(edits):
        text = text[:start] + ' ' + text[end:]
    return re.sub(r'\s+', ' ', text).strip(), annotations, list(dict.fromkeys(diagnostics))


def extract_unbracketed_classroom(text, known_classrooms):
    """Recover only a catalog-backed trailing room token, with a teacher anchor."""
    known = {subject_key(value): value for value in known_classrooms}
    match = re.search(r'\s+(?:\(?\s*ауд\.?\s*|\(\s*)?([\w-]+)\s*\)?\s*$', text, re.IGNORECASE)
    if not match:
        return text, None, []
    prefix = text[:match.start()].rstrip()
    if not TEACHER_END.search(' ' + prefix):
        return text, None, []
    if subject_key(match[1]) not in known:
        return text, None, ['unresolved_classroom']
    return prefix, known[subject_key(match[1])], ['classroom_brackets_recovered']

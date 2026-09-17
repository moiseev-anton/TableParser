"""Versioned weak-label repairs and synthetic notes; no production decoder changes."""

import re

from extraction_ml import bio_labels

POLICY = 'literal_hours_v1'
HOURS = re.compile(r'(?<!\w)\d+\s*ч(?:ас(?:а|ов)?)?\.?(?!\w)', re.I)
NOTES = ('СР', 'СР 1ч', 'Самостоятельная работа 1ч',
         'Консультация 1ч.', 'Консультация перед экзаменом 1ч.', 'СР 2ч')


def repair(row):
    """Only repair existing part spans; reject ambiguous targets rather than guess."""
    spans = []
    for span in row['spans']:
        if span['field'] != 'part':
            spans.append(dict(span))
            continue
        matches = list(HOURS.finditer(span['text']))
        if len(matches) != 1:
            raise ValueError('Part span must contain exactly one hour marker')
        match = matches[0]
        start, end = span['start'] + match.start(), span['start'] + match.end()
        spans.append(dict(span, start=start, end=end, text=row['raw_cell'][start:end]))
    bio_labels(row['raw_cell'], spans)
    return dict(row, spans=spans, label_policy=POLICY)


def variants(row):
    """Insert explicit notes into clean original training rows, preserving all offsets."""
    if row['augmentation'] != 'original':
        return []
    if any(s['field'] not in ('subject', 'teacher', 'classroom') for s in row['spans']):
        return []
    teachers = [s for s in row['spans'] if s['field'] == 'teacher']
    if len(teachers) != 1:
        return []
    result = []
    for index, note in enumerate(NOTES):
        for where, pos in [('before_teacher', teachers[0]['start']), ('at_end', len(row['raw_cell']))]:
            marker = '(' + note + ')'
            insertion = marker + ' ' if where == 'before_teacher' else ' ' + marker
            raw = row['raw_cell'][:pos] + insertion + row['raw_cell'][pos:]
            start = pos if where == 'before_teacher' else pos + 1
            spans = []
            for s in row['spans']:
                if s['start'] < pos < s['end']:
                    raise ValueError('Insertion splits a field')
                a = s['start'] + (len(insertion) if s['start'] >= pos else 0)
                b = s['end'] + (len(insertion) if s['start'] >= pos else 0)
                spans.append(dict(s, start=a, end=b, text=raw[a:b]))
            spans.append(dict(field='annotation', start=start, end=start+len(marker), text=marker))
            match = HOURS.search(marker)
            if match:
                spans.append(dict(field='part', start=start+match.start(), end=start+match.end(), text=match[0]))
            variant = dict(row, id=row['id'] + f':note_v1_{index}_{where}', parent_id=row['id'],
                augmentation=f'note_v1_{index}_{where}', raw_cell=raw, spans=spans, label_policy=POLICY)
            bio_labels(raw, spans)
            result.append(variant)
    return result

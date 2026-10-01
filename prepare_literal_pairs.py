"""Prepare reviewable literal/value pairs from confirmed extraction preparation."""
import argparse
import hashlib
import re
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

from extraction_ml import bio_labels
from file_utils import digest, read_json, save_json


def propose(case):
    """Use the unclaimed interval, never search canonical text into existence."""
    issues = case.get('issues', [])
    if (len(case.get('lessons', [])) != 1 or len(issues) != 1
            or issues[0].get('reason') != 'not_found'):
        return None, 'requires_multiple_or_structural_alignment'
    raw = case['raw_cell']
    issue = issues[0]
    field, target = issue.get('field'), issue.get('value')
    if field not in {'subject', 'teacher', 'classroom'} or not isinstance(target, str):
        return None, 'unsupported_field'
    spans = sorted(case.get('spans', []), key=lambda s: s['start'])
    gaps, cursor = [], 0
    for span in spans:
        start, end = span['start'], span['end']
        if not (cursor <= start < end <= len(raw)) or raw[start:end] != span['text']:
            return None, 'invalid_or_overlapping_anchor'
        gaps.append((cursor, start))
        cursor = end
    gaps.append((cursor, len(raw)))
    candidates = []
    for start, end in gaps:
        # The room anchor excludes its parentheses. Do not attach its opening
        # delimiter to the preceding teacher/subject interval.
        if any(s['field'] == 'classroom' and s['start'] == end for s in spans):
            prefix = raw[start:end].rstrip()
            if prefix.endswith('('):
                end = start + len(prefix) - 1
        # Brackets delimit rooms; never trim punctuation from subjects/names.
        trim = ' \t\r\n()' if field == 'classroom' else ' \t\r\n'
        while start < end and raw[start] in trim:
            start += 1
        while start < end and raw[end-1] in trim:
            end -= 1
        if start == end or all(c in '() \t\r\n' for c in raw[start:end]):
            continue
        candidates.append((start, end))
    if len(candidates) != 1:
        return None, 'non_unique_unclaimed_interval'
    start, end = candidates[0]
    literal = raw[start:end]
    if field == 'teacher':
        name = re.fullmatch(r'([А-Яа-яЁё-]+)(?:\s+[А-Яа-яЁё]\.\s*[А-Яа-яЁё]\.?)?', literal)
        valid = name and name[1].casefold() == target.split()[0].casefold()
    elif field == 'classroom':
        valid = re.fullmatch(r'[0-9A-Za-zА-Яа-яЁё-]+', literal)
    else:
        valid = SequenceMatcher(None, literal.casefold(), target.casefold()).ratio() >= .85
    if not valid:
        return None, 'literal_shape_requires_review'
    proposed = dict(start=start, end=end, text=literal, field=field, lesson=0,
                    value=literal, status='weak_unreviewed')
    literal_spans = [dict(s, value=s['text'], status='weak_unreviewed') for s in spans] + [proposed]
    literal_spans.sort(key=lambda s: s['start'])
    try:
        bio_labels(raw, literal_spans)
    except (ValueError, KeyError, TypeError) as error:
        return None, 'bio_validation: ' + str(error)
    return dict(field=field, start=start, end=end, literal=literal,
                confirmed_value=target, literal_spans=literal_spans,
                method='single_unclaimed_interval_with_shape_guard'), None


def prepare(source, output):
    cases = read_json(source)
    records = []
    for case in cases:
        if case.get('review_category') != 'literal_value_differs_from_confirmed':
            continue
        pair, reason = propose(case)
        records.append(dict(id=hashlib.sha256(case['raw_cell'].encode()).hexdigest()[:20],
                            raw_cell=case['raw_cell'], cohort=case['cohort'],
                            sources=case['sources'], confirmed_lessons=case['lessons'],
                            pair=pair, unresolved_reason=reason,
                            boundary_status='proposed_not_human_verified',
                            training_eligible=False))
    output.mkdir(parents=True, exist_ok=False)
    save_json(output/'pairs.json', records)
    summary = dict(cases=len(records), proposed=sum(r['pair'] is not None for r in records),
                   unresolved=sum(r['pair'] is None for r in records),
                   fields=dict(Counter(r['pair']['field'] for r in records if r['pair'])),
                   source=str(source.resolve()), source_sha256=digest(source),
                   code_sha256=digest(Path(__file__)), automatic_training=False)
    save_json(output/'summary.json', summary)
    lines = ['# Буквальные фрагменты и подтверждённые значения', '',
             'Границы предложены автоматически и не подтверждены человеком. Это не глобальные замены.',
             'Значения подтверждены только в контекстах sources; инициалы не дописываются в исходный текст.',
             'Ни одна запись пока не допущена к обучению. Это не очередь review-confirm.', '']
    for i, row in enumerate(records, 1):
        lines.extend([f'## {i}. {row["id"]}', '', row['raw_cell'], ''])
        pair = row['pair']
        lines.append(f'`{pair["field"]}`: **{pair["literal"]}** → **{pair["confirmed_value"]}**'
                     if pair else 'Нужен отдельный разбор: '+row['unresolved_reason'])
        lines.append('')
    (output/'README.md').write_text('\n'.join(lines), encoding='utf-8')
    print(summary)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--source', type=Path, required=True)
    cli.add_argument('--output', type=Path, required=True)
    args = cli.parse_args()
    prepare(args.source, args.output)

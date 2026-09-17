"""Prepare weak character-span labels for future extraction models, without training."""

import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from config.loader import load_yaml
from config.settings import settings
from knowledge_store import KnowledgeStore, encode
from lesson_annotations import extract_annotations


def split_for(raw):
    # All outputs and contexts for the same raw text stay in one partition.
    bucket = int(hashlib.sha256(raw.encode('utf-8')).hexdigest()[:8], 16) % 10
    return 'test' if bucket == 0 else 'dev' if bucket == 1 else 'train'


def dataset_split(raw, reported_raw):
    # User-described difficult cases are known development material, never a blind test.
    return 'dev' if raw in reported_raw else split_for(raw)


def occurrences(raw, value):
    if not value:
        return []
    pattern = r'(?<!\w)' + r'\s*'.join(re.escape(p) for p in value.strip().split()) + r'(?!\w)'
    return [(m.start(), m.end()) for m in re.finditer(pattern, raw, re.IGNORECASE)]


def align(raw, lessons, swaps):
    spans, unresolved = [], []
    def add(field, value, alternatives, lesson):
        matches = set()
        for surface in [value] + alternatives:
            matches.update(occurrences(raw, surface))
        if len(matches) != 1:
            unresolved.append({'lesson': lesson, 'field': field, 'value': value,
                               'reason': 'not_found' if not matches else 'ambiguous_location'})
            return
        start, end = matches.pop()
        spans.append({'start': start, 'end': end, 'text': raw[start:end], 'field': field,
                      'lesson': lesson, 'value': value, 'status': 'weak_unreviewed'})
    for index, row in enumerate(lessons):
        subject, embedded, _ = extract_annotations(row.get('subject') or '')
        for field, value, kind in [('subject', subject, 'subjects'),
                                   ('teacher', row.get('teacher'), 'teachers'),
                                   ('classroom', row.get('classroom'), 'classrooms')]:
            if value:
                aliases = [k for k, v in swaps.get(kind, {}).items() if v == value]
                add(field, value, aliases, index)
        annotations = row.get('annotations') or embedded
        if isinstance(annotations, str):
            annotations = json.loads(annotations)
        for annotation in annotations:
            add('annotation', annotation['raw'], [], index)
        for field, pattern in [('subgroup', r'\(\s*([12])\s*п\s*\)'),
                               ('part', r'\(\s*(?:(?:СР|Самостоятельная\s+работа)\s+)?1\s*ч\.?\s*\)')]:
            if int(row.get(field) or 0):
                markers = list(re.finditer(pattern, raw, re.IGNORECASE))
                if field == 'subgroup':
                    markers = [m for m in markers if int(m[1]) == int(row[field])]
                if len(lessons) == 1 and len(markers) == 1:
                    m = markers[0]
                    spans.append({'start': m.start(), 'end': m.end(), 'text': m[0], 'field': field,
                                  'lesson': index, 'value': int(row[field]), 'status': 'weak_unreviewed'})
                else:
                    unresolved.append({'lesson': index, 'field': field, 'value': row[field],
                                       'reason': 'structural_relation_requires_review'})
    # Nested annotation/part spans are legitimate; other overlaps need review.
    for i, span in enumerate(spans):
        for other in spans[i + 1:]:
            if max(span['start'], other['start']) < min(span['end'], other['end']):
                if {span['field'], other['field']} != {'annotation', 'part'}:
                    unresolved.append({'reason': 'overlapping_spans', 'fields': [span['field'], other['field']]})
    return spans, unresolved


def main():
    swaps = load_yaml(settings.SWAPS_FILE, default={})
    reported_path = settings.BASE_DIR / 'tests/fixtures/reported_lesson_cases.json'
    reported_cases = json.loads(reported_path.read_text(encoding='utf-8')) if reported_path.exists() else []
    reported_raw = {case['raw_cell'] for case in reported_cases}
    variants, digests, excluded = {}, {}, []
    paths = sorted((settings.DATA_DIR / 'archive').glob('schedule_from_google_*.csv'))
    paths += sorted(settings.DATA_DIR.glob('schedule_from_google_*.csv'))
    seen_hashes = set()
    for path in paths:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest in seen_hashes:
            continue
        with path.open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.DictReader(stream)
            if 'parse_source' in (reader.fieldnames or []):
                excluded.append(str(path))
                continue
            required = {'raw_cell', 'subject', 'teacher', 'classroom', 'part', 'subgroup',
                        'sheet_name', 'group', 'date', 'lesson_number'}
            if not required <= set(reader.fieldnames or []):
                raise ValueError(f'Missing schedule columns: {path}')
            groups = defaultdict(list)
            for number, row in enumerate(reader, 1):
                if None in row or any(v is None for v in row.values()):
                    raise ValueError(f'Malformed CSV: {path}:{number}')
                context = {k: row[k] for k in ('sheet_name', 'group', 'date', 'lesson_number')}
                lesson = {k: row[k] or None for k in ('subject', 'teacher', 'classroom')}
                lesson.update({k: int(row[k] or 0) for k in ('part', 'subgroup')})
                if row.get('annotations'):
                    lesson['annotations'] = json.loads(row['annotations'])
                groups[row['raw_cell'], encode(context)].append((number, lesson))
        seen_hashes.add(digest)
        digests[str(path)] = digest
        for (raw, context), rows in groups.items():
            lessons = sorted([r for _, r in rows], key=encode)
            key = (raw, encode(lessons), 'archive')
            entry = variants.setdefault(key, {'raw_cell': raw, 'lessons': lessons, 'output_status': 'archive_unreviewed', 'sources': []})
            entry['sources'].append({'file': str(path), 'records': [n for n, _ in rows], 'context': json.loads(context)})
    store = KnowledgeStore(settings.KNOWLEDGE_DB)
    with store.connect() as db:
        confirmed = db.execute('SELECT * FROM confirmed_corrections WHERE id NOT IN (SELECT correction_id FROM correction_revocations)').fetchall()
    for row in confirmed:
        lessons = json.loads(row['output'])
        variants[row['raw_cell'], encode(lessons), f"confirmation:{row['id']}"] = {
            'raw_cell': row['raw_cell'], 'lessons': lessons, 'output_status': 'confirmed_output',
            'sources': [{'correction_id': row['id'], 'context': json.loads(row['context'])}]}
    for case in reported_cases:
        _, extracted_notes, _ = extract_annotations(case['raw_cell'])
        lessons = []
        for lesson, kinds in zip(case['expected'], case['annotation_kinds']):
            notes = [dict(next(note for note in extracted_notes if note['kind'] == kind)) for kind in kinds]
            lessons.append(dict(lesson, annotations=notes))
        variants[case['raw_cell'], encode(lessons), 'reported:' + case['id']] = {
            'raw_cell': case['raw_cell'], 'lessons': lessons, 'output_status': 'user_reported_output',
            'sources': [{'file': str(reported_path), 'case_id': case['id'],
                         'interpretation': case.get('interpretation'),
                         'later_corrected_classroom': case.get('later_corrected_classroom'),
                         'rejected_historical_guess': case.get('rejected_historical_guess')}]}
    raw_variants = defaultdict(set)
    for row in variants.values():
        raw_variants[row['raw_cell']].add(encode(row['lessons']))
    counts, results = Counter(), []
    for key, row in variants.items():
        spans, unresolved = align(row['raw_cell'], row['lessons'], swaps)
        row.update(id=hashlib.sha256(encode(key).encode()).hexdigest()[:20], spans=spans, unresolved=unresolved,
                   split=dataset_split(row['raw_cell'], reported_raw), span_status='weak_unreviewed',
                   multiple_output_variants=len(raw_variants[row['raw_cell']]) > 1)
        # Full outputs are not character-boundary supervision, even when confirmed.
        row['weak_training_candidate'] = (len(row['lessons']) == 1 and not unresolved
                                           and not row['multiple_output_variants'] and bool(spans))
        counts['examples'] += 1
        counts['weak_training_candidates'] += row['weak_training_candidate']
        counts['confirmed_outputs'] += row['output_status'] == 'confirmed_output'
        counts[row['split']] += 1
        counts.update('unresolved_' + r['reason'] for r in unresolved)
        results.append(row)
    output = settings.DATA_DIR / 'extraction' / datetime.now().strftime('%Y-%m-%d_%H-%M-%S-%f')
    output.mkdir(parents=True, exist_ok=False)
    with (output / 'dataset.jsonl').open('w', encoding='utf-8', newline='') as stream:
        for row in results:
            stream.write(json.dumps(row, ensure_ascii=False) + '\n')
    review = sorted(results, key=lambda r: (r['output_status'] != 'confirmed_output', not bool(r['unresolved']), r['id']))[:20]
    (output / 'span_review.json').write_text(json.dumps(review, ensure_ascii=False, indent=2), encoding='utf-8')
    summary = {'counts': dict(counts), 'unique_raw': len(raw_variants), 'input_sha256': digests,
               'reported_cases': len(reported_cases),
               'reported_cases_sha256': hashlib.sha256(reported_path.read_bytes()).hexdigest() if reported_cases else None,
               'excluded_generated_files': excluded, 'code_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
               'swaps_sha256': hashlib.sha256(settings.SWAPS_FILE.read_bytes()).hexdigest(),
               'limitations': ['No manually confirmed boundaries yet; these are weak labels, not ground truth.',
                   'Confirmed values do not prove character spans. Missing text is never invented.',
                   'Split groups exact raw strings only; near duplicates and shared templates may leak.',
                   'Overlaps and segment relations require a richer schema than a flat BIO sequence.',
                   'Current parser supplies annotation migration only; this dataset does not measure extraction accuracy.']}
    (output / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    from audit_archive import signature
    from parsers import parse_lesson_cell
    challenges = json.loads((settings.BASE_DIR / 'tests/fixtures/extraction_challenges.json').read_text(encoding='utf-8'))
    for case in challenges:
        case['origin'] = 'synthetic_developer_example_not_independent_test'
        case['actual'] = parse_lesson_cell(case['raw'], known_subjects=['Математика', 'Тестирование ИС'], known_classrooms=['1207'])
        actual_kinds = sorted({a['kind'] for row in case['actual'] for a in row.get('annotations', [])})
        case['matches'] = signature(case['actual']) == signature(case['expected']) and actual_kinds == sorted(case.get('annotation_kinds', []))
    (output / 'challenge_baseline.json').write_text(json.dumps(challenges, ensure_ascii=False, indent=2), encoding='utf-8')
    (output / 'README.md').write_text('# Подготовка разметки извлечения\n\n'
        f'Примеров: {counts["examples"]}, разных строк: {len(raw_variants)}. '
        f'Кандидатов для слабого обучения: {counts["weak_training_candidates"]}.\n\n'
        'dataset.jsonl содержит исходный текст, значения и предполагаемые границы. '
        'start включительно, end исключительно; raw_cell[start:end] равно text.\n\n'
        'span_review.json — 20 примеров для просмотра границ, а не очередь review-confirm. '
        'Статус confirmed_output подтверждает значения, но не границы. '
        'Ни одна граница пока не считается вручную проверенной.\n', encoding='utf-8')
    print(json.dumps({'output': str(output), 'counts': dict(counts), 'unique_raw': len(raw_variants)}, ensure_ascii=False))


if __name__ == '__main__':
    main()

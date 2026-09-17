"""Prepare a pending, multi-lesson review pack; never confirm or train from it."""

import argparse
import ast
import hashlib
import json
import re
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path

from extraction_dataset import align
from extraction_ml import normalized_raw
from extraction_review import save_json
from parsers import parse_lesson_cell


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def tags(raw, lessons):
    result = set()
    if len(lessons) > 1:
        result.add('multiple_lessons')
    if any(int(r.get('part') or 0) for r in lessons):
        result.add('parts')
    if any(int(r.get('subgroup') or 0) for r in lessons):
        result.add('subgroups')
    if {'parts', 'subgroups'} <= result:
        result.add('mixed_parts_subgroups')
    if raw.count('(') != raw.count(')'):
        result.add('broken_brackets')
    if re.search(r'\d+\s*ч\b', raw, re.I):
        result.add('hours')
    if any(r.get('annotations') for r in lessons):
        result.add('annotation')
        teacher = re.search(r'[А-ЯЁа-яё-]+\s+[А-ЯЁ]\.\s*[А-ЯЁ]\.', raw)
        if teacher and re.search(r'СР|Самостоятельная|Консультация|Экзамен', raw[teacher.end():].split('/')[0], re.I):
            result.add('annotation_after_teacher')
    if '/' in raw and len(lessons) == 1:
        result.add('protected_slash')
    if re.search(r'[А-ЯЁ]\.\s*[А-ЯЁ]\.\s+\d{3,5}\s*\)?$', raw):
        result.add('room_without_opening_bracket')
    return result


def close_to(raw, references):
    """Same 0.85 criterion as v2, with safe upper bounds to skip distant pairs."""
    text = normalized_raw(raw)
    for other in references:
        matcher = SequenceMatcher(None, text, normalized_raw(other), autojunk=False)
        if matcher.real_quick_ratio() >= .85 and matcher.quick_ratio() >= .85 and matcher.ratio() >= .85:
            return True
    return False


def select_diverse(rows, limit):
    pool = sorted(rows, key=lambda r: r['id'])
    selected, counts = [], Counter()
    while pool and len(selected) < limit:
        row = max(pool, key=lambda r: sum(1 / (1 + counts[t]) for t in r['selection_tags']))
        pool.remove(row)
        if close_to(row['raw_cell'], [r['raw_cell'] for r in selected]):
            continue
        selected.append(row)
        counts.update(row['selection_tags'])
    return selected


def prepare(dataset, model_runs, output, limit=12):
    rows = [json.loads(line) for line in dataset.read_text(encoding='utf-8').splitlines()]
    base = Path(__file__).resolve().parent
    reported_path = base / 'tests/fixtures/reported_lesson_cases.json'
    reported = json.loads(reported_path.read_text(encoding='utf-8'))
    exposed = [r['raw_cell'] for r in reported]
    exposed += [r['raw'] for r in json.loads((base / 'tests/fixtures/extraction_challenges.json').read_text(encoding='utf-8'))]
    exposure_paths = list((base / 'data/extraction').glob('review_*/*.json'))
    training, inputs = [], {str(dataset.resolve()): digest(dataset), str(reported_path): digest(reported_path)}
    for path in (base / 'tests').glob('test_*.py'):
        # Regression test literals are already known examples, even outside fixtures.
        tree = ast.parse(path.read_text(encoding='utf-8-sig'))
        exposed += [node.value for node in ast.walk(tree) if isinstance(node, ast.Constant)
                    and isinstance(node.value, str) and len(node.value) >= 10
                    and re.search('[А-Яа-яЁё]', node.value)]
        inputs[str(path.resolve())] = digest(path)
    for path in (base / 'data/extraction').glob('*/span_review.json'):
        exposed += [r['raw_cell'] for r in json.loads(path.read_text(encoding='utf-8'))]
        inputs[str(path.resolve())] = digest(path)
    for path in exposure_paths:
        item = json.loads(path.read_text(encoding='utf-8-sig'))
        if isinstance(item, dict) and 'raw_cell' in item:
            exposed.append(item['raw_cell'])
            inputs[str(path.resolve())] = digest(path)
    for run in model_runs:
        path = run / 'training_manifest.json'
        training += [r['raw_cell'] for r in json.loads(path.read_text(encoding='utf-8'))]
        inputs[str(path.resolve())] = digest(path)
    # Older prepared structural packs must not silently become fresh controls.
    for path in (base / 'data/extraction').glob('structural_*/manifest.json'):
        exposed += json.loads(path.read_text(encoding='utf-8'))['excluded_from_future_training_raw']
        inputs[str(path.resolve())] = digest(path)
    subjects = sorted({l['subject'] for r in rows for l in r['lessons'] if l.get('subject')})
    rooms = sorted({l['classroom'] for r in rows for l in r['lessons'] if l.get('classroom')})
    grouped = defaultdict(list)
    for row in rows:
        grouped[row['raw_cell']].append(row)
    candidates, development, rejected = [], [], Counter()
    for raw, variants in sorted(grouped.items()):
        # Selection uses structure and surface form, never model correctness.
        source = variants[0]
        if any(r['output_status'] != 'archive_unreviewed' for r in variants):
            continue
        lessons = parse_lesson_cell(raw, known_subjects=subjects, known_classrooms=rooms)
        selection = tags(raw, lessons)
        if not selection:
            continue
        if selection & {'parts', 'broken_brackets', 'annotation_after_teacher', 'room_without_opening_bracket'}:
            development.append({'id': hashlib.sha256(raw.encode()).hexdigest()[:20],
                                'raw_cell': raw, 'selection_tags': sorted(selection),
                                'status': 'pending_development_structure', 'parser_proposal': lessons,
                                'archive_variants': [{'lessons': r['lessons'], 'sources': r['sources']} for r in variants],
                                'decision': {'lessons': lessons, 'complete': False, 'reviewer': '', 'evidence': ''}})
        if source['split'] != 'test':
            continue
        if close_to(raw, exposed):
            rejected['previously_exposed_or_similar'] += 1
            continue
        if close_to(raw, training):
            rejected['similar_to_training'] += 1
            continue
        spans, unresolved = align(raw, lessons, {})
        candidates.append({'schema_version': 1, 'id': hashlib.sha256(raw.encode()).hexdigest()[:20],
            'status': 'pending_structure', 'raw_cell': raw, 'selection_tags': sorted(selection),
            'archive_variants': [{'lessons': r['lessons'], 'sources': r['sources']} for r in variants],
            'parser_proposal': lessons, 'proposed_spans': spans, 'unresolved_alignment': unresolved,
            'decision': {'lessons': lessons, 'complete': False, 'reviewer': '', 'evidence': ''}})
    selected = select_diverse(candidates, limit)
    supplement = select_diverse([r for r in development if not close_to(r['raw_cell'], [s['raw_cell'] for s in selected])], 6)
    output.mkdir(parents=True, exist_ok=False)
    for item in selected:
        save_json(output / (item['id'] + '.json'), item)
    save_json(output / 'known_development_cases.json', reported)
    save_json(output / 'development_proposals.json', supplement)
    manifest = {'dataset': str(dataset.resolve()), 'input_sha256': inputs,
                'preparation_code_sha256': {name: digest(base / name) for name in
                    ('structural_review.py', 'parsers.py', 'extraction_dataset.py', 'lesson_annotations.py')},
                'eligible': len(candidates), 'selected': len(selected), 'rejected': dict(rejected),
                'ids': [r['id'] for r in selected],
                'excluded_from_future_training_raw': [r['raw_cell'] for r in selected],
                'coverage': dict(Counter(t for r in selected for t in r['selection_tags'])),
                'development_coverage': dict(Counter(t for r in supplement for t in r['selection_tags'])),
                'status': 'pending_structure', 'selection_uses_model_predictions': False,
                'limitations': ['Not confirmed boundaries or training labels.',
                    'Current parser proposal is not ground truth. Archive versions can disagree.',
                    'Text distance from known training does not exclude shared templates or all prior exposure.',
                    'Before subsequent training exclude these strings and near duplicates, including augmentations.',
                    'Known development cases are separate and cannot measure independent accuracy.']}
    save_json(output / 'manifest.json', manifest)
    lines = ['# Проверка сложных строк', '',
        f'Новых кандидатов: {len(selected)}. Все ожидают проверки структуры.', '',
        'Для каждого ID проверьте число занятий, предмет, преподавателя, кабинет, примечание, part и subgroup. '
        'part=0 / subgroup=0 означает отсутствие такого разделения. 1ч — длительность, а part — последовательность. '
        'Можно ответить ID в чате и описать исправления. JSON редактировать необязательно.', '',
        'Это отдельная структурная подборка: команды review-confirm и extraction_review confirm к ней неприменимы. '
        'Предполагаемые границы в JSON ещё не подтверждены; неоднозначные и общие фрагменты требуют следующего этапа.', '',
        'Показан разбор текущего парсера. Он может отличаться от архивной ручной обработки; все архивные варианты сохранены в JSON. '
        'Имена и кабинеты не следует угадывать по предложению: при нехватке контекста укажите, что решение неизвестно.', '']
    for item in selected:
        lines += [f"## {item['id']}", '', '```text', item['raw_cell'], '```', '',
                  'Признаки: ' + ', '.join(item['selection_tags']), '',
                  '| part | subgroup | Предмет | Преподаватель | Кабинет | Примечание |', '|---|---|---|---|---|---|']
        for lesson in item['parser_proposal']:
            values = [lesson.get(k) for k in ('part', 'subgroup', 'subject', 'teacher', 'classroom')]
            values.append('; '.join(a['raw'] for a in lesson.get('annotations', [])))
            lines.append('| ' + ' | '.join(str(v if v is not None else '—').replace('|', '\\|').replace('\n', ' ') for v in values) + ' |')
        if item['unresolved_alignment']:
            lines += ['', 'Привязка фрагментов к занятиям пока неоднозначна; здесь проверяем предложенный состав занятий.']
        source = item['archive_variants'][0]['sources'][0]
        lines += ['', 'Источник: `' + str(source.get('file')) + '`, контекст: ' + json.dumps(source.get('context'), ensure_ascii=False), '']
    lines += ['## Уже знакомая диагностика', '',
              '21 исторический пример из обсуждения сохранён отдельно в known_development_cases.json. '
              'Он включает смешанные части/подгруппы и повреждённые скобки. Повторно подтверждать его целиком сейчас не требуется.', '']
    dev_lines = ['# Дополнительная проверка разработки', '',
                 'Эти строки не являются независимым контролем: могли встречаться в обучении или быть похожими на обсуждённые. '
                 'Проверьте состав занятий и поля; можно ответить ID в чате. Все решения пока pending.', '']
    for item in supplement:
        dev_lines += [f"## {item['id']}", '', '```text', item['raw_cell'], '```', '',
                      '```json', json.dumps(item['decision']['lessons'], ensure_ascii=False, indent=2), '```', '']
    (output / 'DEVELOPMENT.md').write_text('\n'.join(dev_lines), encoding='utf-8')
    (output / 'README.md').write_text('\n'.join(lines), encoding='utf-8')
    print(json.dumps({k: manifest[k] for k in ('eligible', 'selected', 'coverage', 'rejected')}, ensure_ascii=False))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--dataset', type=Path, required=True)
    cli.add_argument('--model-run', type=Path, action='append', required=True)
    cli.add_argument('--output', type=Path, required=True)
    cli.add_argument('--limit', type=int, default=12)
    args = cli.parse_args()
    if args.limit < 1:
        cli.error('--limit must be positive')
    prepare(args.dataset, args.model_run, args.output, args.limit)

"""Offline structural graph and segmented ML diagnostics; no training or application."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from config.loader import load_yaml
from config.settings import settings
from extraction_review import read_json, save_json
from extraction_structure import attach_ml, build_graph
from extraction_v2 import predict_joint
from parsers import parse_lesson_cell


def evaluate(labels, model_run, output):
    import joblib
    checked = [json.loads(line) for line in labels.read_text(encoding='utf-8').splitlines()]
    if not checked or any(r['label_status'] != 'confirmed_structure' or not r['decision']['complete'] for r in checked):
        raise ValueError('Explicitly confirmed structures required')
    manifest_path = labels.parent / 'manifest.json'
    if hashlib.sha256(labels.read_bytes()).hexdigest() != read_json(manifest_path)['labels_sha256']:
        raise ValueError('Confirmed label snapshot changed')
    cases = [{'id': r['id'], 'raw_cell': r['raw_cell'], 'lessons': r['decision']['lessons'],
              'role': r['evaluation_role'], 'structure_status': 'confirmed_structure'} for r in checked]
    reported_path = settings.BASE_DIR / 'tests/fixtures/reported_lesson_cases.json'
    reported = read_json(reported_path)
    subjects = [l['subject'] for r in reported for l in r['expected'] if l.get('subject')]
    rooms = [l['classroom'] for r in reported for l in r['expected'] if l.get('classroom')]
    for r in reported:
        parsed = parse_lesson_cell(r['raw_cell'], known_subjects=subjects, known_classrooms=rooms)
        lessons = []
        for index, lesson in enumerate(r['expected']):
            notes = parsed[index]['annotations'] if index < len(parsed) else []
            lessons.append(dict(lesson, annotations=notes))
        cases.append({'id': r['id'], 'raw_cell': r['raw_cell'], 'lessons': lessons,
                      'role': 'known_historical_development',
                      'structure_status': 'user_reported_values_parser_annotation_boundaries'})
    model = joblib.load(model_run / 'model.joblib')
    swaps = load_yaml(settings.SWAPS_FILE, default={})
    results, counts = [], Counter()
    for case in cases:
        graph = build_graph(case['raw_cell'], case['lessons'], swaps)
        graph = attach_ml(graph, lambda raw: predict_joint(raw, model['vectorizer'], model['heads']))
        results.append(dict(case, graph=graph))
        counts['cells'] += 1
        counts['lessons'] += len(graph['lessons'])
        counts['cells_with_unresolved_links'] += bool(graph['issues'])
        counts['fragments'] += len(graph['fragments'])
        counts['ml_exact_fragment_agreements'] += sum(f['ml_exact_agreement'] for f in graph['fragments'])
        counts['shared_bindings'] += sum(b['origin'] == 'shared' for n in graph['lessons'] for b in n['bindings'])
        counts.update('issue_' + issue['reason'] for issue in graph['issues'])
    output.mkdir(parents=True, exist_ok=False)
    save_json(output / 'graphs.json', results)
    inputs = [labels, manifest_path, model_run / 'model.joblib', reported_path, settings.SWAPS_FILE,
              Path(__file__), settings.BASE_DIR / 'extraction_structure.py', settings.BASE_DIR / 'extraction_v2.py',
              settings.BASE_DIR / 'parsers.py', settings.BASE_DIR / 'lesson_annotations.py']
    save_json(output / 'summary.json', {'counts': dict(counts),
              'input_sha256': {str(p.resolve()): hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs},
              'limitations': ['Structures supplied from confirmed/reported values, not predicted by ML.',
                             'Fragment agreement is against weak alignment, not independently reviewed boundaries.',
                             'ML receives each segment independently; teacher-only continuations lack subject context.',
                             'No automatic application, training, or new independent accuracy estimate.']})
    lines = ['# Связи полей с занятиями', '',
             'Структура взята из подтверждённых значений. Границы предварительные. '
             'Совпадение ML с ними — диагностика, не точность на эталонных границах.', '',
             f"Строк: {counts['cells']}, занятий: {counts['lessons']}.", '']
    for row in results:
        graph = row['graph']
        lines += ['## ' + row['id'], '', '```text', row['raw_cell'], '```', '',
                  'Роль: ' + row['role'], '', '| Занятие | part | subgroup | Поле | Фрагмент | Связь |',
                  '|---|---|---|---|---|---|']
        fragments = {f['id']: f for f in graph['fragments']}
        for node in graph['lessons']:
            for binding in node['bindings']:
                fragment = fragments.get(binding['fragment'])
                text = fragment['text'] if fragment else 'НЕ ПРИВЯЗАНО: ' + str(binding['value'])
                lines.append('| ' + ' | '.join(str(x).replace('|', '\\|').replace('\n', ' ') for x in
                             (node['id'], node['part'], node['subgroup'], binding['target'], text, binding['origin'])) + ' |')
        if graph['issues']:
            lines += ['', 'Нерешённые привязки: `' + json.dumps(graph['issues'], ensure_ascii=False) + '`']
        lines.append('')
    (output / 'README.md').write_text('\n'.join(lines), encoding='utf-8')
    print(json.dumps(dict(counts), ensure_ascii=False))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('labels', 'model-run', 'output'):
        cli.add_argument('--' + name, type=Path, required=True)
    args = cli.parse_args()
    evaluate(args.labels, args.model_run, args.output)

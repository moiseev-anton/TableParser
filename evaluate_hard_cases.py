"""Reproducible development diagnostics, not independent accuracy or deployment."""

import argparse
from collections import Counter
from pathlib import Path

from extraction_ml import span_metrics
from extraction_review import read_json, save_json
from extraction_value_metrics import POLICY, value_metrics, value_span
from prospective_extraction import digest
from prospective_review import predictor

FIELD_MAP = {'duration_hours': 'part', 'subgroup_marker': 'subgroup'}


def differences(row):
    def keyed(key):
        result = {}
        for span in row[key]:
            value = value_span(row['raw_cell'], span)
            result[(value['field'], value['start'], value['end'])] = value
        return result
    expected, predicted = keyed('expected_spans'), keyed('predicted_spans')
    return dict(missing=[expected[k] for k in sorted(expected.keys() - predicted.keys())],
                extra=[predicted[k] for k in sorted(predicted.keys() - expected.keys())])


def evaluate(graph_dir, model_dir, output):
    graphs = read_json(graph_dir / 'graphs.json')
    graph_summary = read_json(graph_dir / 'summary.json')
    for name, expected in graph_summary['input_sha256'].items():
        if digest(Path(name)) != expected:
            raise ValueError(f'Graph input changed: {name}')
    model_path = (model_dir / 'model.joblib').resolve()
    if graph_summary['input_sha256'].get(str(model_path)) != digest(model_path):
        raise ValueError('Graph model differs')
    structural = []
    for row in graphs:
        graph = row['graph']
        expected = [dict(s, field=FIELD_MAP.get(s['field'], s['field'])) for s in graph['fragments']]
        item = dict(id=row['id'], raw_cell=row['raw_cell'],
            expected_spans=expected, predicted_spans=graph['ml_proposals'],
            unresolved_links=graph['issues'], boundary_status='weak_alignment',
            role=row['role'])
        item['differences'] = differences(item)
        structural.append(item)
    predict = predictor(model_path)
    known, seen = [], {}
    for row in read_json(model_dir / 'predictions.json'):
        raw = row['raw_cell']
        keys = {(s['field'], s['start'], s['end']) for s in row['expected_spans']}
        if raw in seen:
            if seen[raw] != keys:
                raise ValueError('Conflicting diagnostic labels')
            continue
        seen[raw] = keys
        item = dict(row, predicted_spans=predict(raw))
        item['differences'] = differences(item)
        known.append(item)
    counts = Counter()
    for row in structural:
        for kind, spans in row['differences'].items():
            counts.update(kind + '_' + s['field'] for s in spans)
    inputs = [graph_dir / 'graphs.json', graph_dir / 'summary.json', model_path,
              model_dir / 'predictions.json', Path(__file__),
              Path(__file__).with_name('extraction_value_metrics.py')]
    summary = dict(
        structural=dict(cases=len(structural), unique_raw=len({r['raw_cell'] for r in structural}),
            exact=span_metrics(structural), values=value_metrics(structural),
            differences=dict(counts), unresolved_cells=sum(bool(r['unresolved_links']) for r in structural)),
        known_diagnostics=dict(cases=len(known), exact=span_metrics(known), values=value_metrics(known)),
        value_policy=POLICY, automatic_application=False,
        input_sha256={str(p.resolve()): digest(p) for p in inputs},
        limitations=['Known development examples, no independent accuracy estimate.',
            'Structure and segment splitting use supplied expected lessons, not ML inference.',
            'Structural boundaries are weak alignments; historical annotations come from the parser.',
            'Metrics include missing and extra spans but do not measure lesson assembly or identity.',
            'The two cohorts may overlap and must not be pooled.'])
    output.mkdir(parents=True, exist_ok=False)
    save_json(output / 'summary.json', summary)
    save_json(output / 'structural_cases.json', structural)
    save_json(output / 'known_cases.json', known)
    lines = ['# Проверка сложных случаев', '',
        'Диагностика известных примеров. Структура задана ожидаемыми занятиями; '
        'границы получены предварительным выравниванием. Это не независимая точность.', '',
        f"Структурных строк: {len(structural)}. Совпадений после допуска скобок: "
        f"{summary['structural']['values']['exact_cells']}. Известных одиночных строк: {len(known)}; "
        f"точных совпадений: {summary['known_diagnostics']['exact']['exact_cells']}.", '']
    for row in structural + known:
        diff = row['differences']
        if not diff['missing'] and not diff['extra']:
            continue
        lines += ['## ' + row['id'], '', row['raw_cell'], '']
        for key, title in [('missing', 'Не совпало с ожидаемым'), ('extra', 'Лишнее или другие границы')]:
            lines += [f"- {title}: {s['field']} — `{s['text']}` [{s['start']}:{s['end']}]" for s in diff[key]]
        lines.append('')
    (output / 'README.md').write_text('\n'.join(lines), encoding='utf-8')
    print(dict(structural_cells=len(structural),
        structural_value_matches=summary['structural']['values']['exact_cells'],
        differences=dict(counts), known_cells=len(known),
        known_exact=summary['known_diagnostics']['exact']['exact_cells']))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('graph-dir', 'model-dir', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    evaluate(args.graph_dir, args.model_dir, args.output)

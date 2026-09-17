"""Paired boundary comparisons; diagnostic files never establish independent accuracy."""

import argparse
import tempfile
from collections import Counter
from pathlib import Path

from extraction_ml import FIELDS, span_key, span_metrics
from extraction_review import read_json, save_json
from prospective_extraction import digest
from prospective_review import score


def indexed(rows):
    result = {}
    for row in rows:
        raw = row['raw_cell']
        for key in ('expected_spans', 'predicted_spans'):
            seen = set()
            for span in row[key]:
                field, start, end = span_key(span)
                if (field not in FIELDS or type(start) is not int or type(end) is not int or
                    not 0 <= start < end <= len(raw) or span.get('text') != raw[start:end]):
                    raise ValueError('Invalid span or source text')
                if (field, start, end) in seen:
                    raise ValueError('Duplicate span')
                seen.add((field, start, end))
        if raw in result:
            if any({span_key(s) for s in result[raw][key]} != {span_key(s) for s in row[key]}
                   for key in ('expected_spans', 'predicted_spans')):
                raise ValueError('Conflicting duplicate raw text')
        else:
            result[raw] = row
    return result


def transition(before, after, gold):
    if before == gold and after == gold:
        return 'both_correct'
    if before != gold and after == gold:
        return 'fixed'
    if before == gold and after != gold:
        return 'regressed'
    return 'both_wrong_unchanged' if before == after else 'both_wrong_changed'


def compare(before, after):
    old, new = indexed(before), indexed(after)
    if old.keys() != new.keys():
        raise ValueError('Different cohorts: refusing to compare only their intersection')
    counts = Counter({k: 0 for k in ('both_correct', 'fixed', 'regressed', 'both_wrong_unchanged', 'both_wrong_changed')})
    fields = {field: Counter(counts) for field in FIELDS}
    cases = []
    for raw in sorted(old):
        a, b = old[raw], new[raw]
        gold = {span_key(s) for s in a['expected_spans']}
        if gold != {span_key(s) for s in b['expected_spans']}:
            raise ValueError('Different reference labels for the same text')
        previous = {span_key(s) for s in a['predicted_spans']}
        current = {span_key(s) for s in b['predicted_spans']}
        status = transition(previous, current, gold)
        counts[status] += 1
        changes = {}
        for field in FIELDS:
            state = transition({s for s in previous if s[0] == field},
                               {s for s in current if s[0] == field}, {s for s in gold if s[0] == field})
            fields[field][state] += 1
            if state != 'both_correct':
                changes[field] = state
        cases.append(dict(raw_cell=raw, status=status, field_status=changes,
                          expected_spans=a['expected_spans'], before_spans=a['predicted_spans'],
                          after_spans=b['predicted_spans']))
    metrics = {name: span_metrics(rows) if rows else None for name, rows in [('before', list(old.values())), ('after', list(new.values()))]}
    deltas = {}
    if before:
        for field in FIELDS:
            a, b = metrics['before']['fields'][field], metrics['after']['fields'][field]
            deltas[field] = {k: b[k]-a[k] if a[k] is not None and b[k] is not None else None
                             for k in ('tp', 'fp', 'fn', 'precision', 'recall', 'f1')}
    return dict(cells=len(old), duplicate_rows_removed=dict(before=len(before)-len(old), after=len(after)-len(new)), transitions=dict(counts), field_transitions=fields,
                metrics=metrics, field_deltas= deltas), cases


def run(baseline, candidate, output, packs=False):
    inputs = {}
    if packs:
        loaded, provenance = [], []
        for pack in (baseline, candidate):
            with tempfile.TemporaryDirectory() as tmp:
                scored = Path(tmp) / 'score'
                score(pack, scored)  # Checks completeness and hashes, recalculates from reviews.
                loaded.append(read_json(scored / 'cases.json'))
                provenance.append(read_json(scored / 'result.json'))
            inputs[str((pack / 'manifest.json').resolve())] = digest(pack / 'manifest.json')
        all_raw = [{r['raw_cell'] for r in read_json(p / 'unlabelled.json')} for p in (baseline, candidate)]
        if all_raw[0] != all_raw[1]:
            raise ValueError('Different full cohorts including excluded cases')
        before, after = loaded
        prospective = all(read_json(p / 'audit.json').get('prospective') is True for p in (baseline, candidate))
        evaluation = 'paired_review_packs' if prospective else 'non_prospective_review_packs'
    else:
        before, after = read_json(baseline), read_json(candidate)
        inputs = {str(p.resolve()): digest(p) for p in (baseline, candidate)}
        provenance, prospective, evaluation = [], False, 'known_diagnostic'
    summary, cases = compare(before, after)
    summary.update(evaluation=evaluation, prospective_protocols=prospective,
        independent_accuracy_claimed=False, review_provenance=provenance, input_sha256=inputs,
        comparison_code_sha256=digest(Path(__file__)), automatic_activation=False,
        limitations=['Same exact raw cohort and reference boundaries required; no silent intersection.',
                     'Diagnostic files may have been used for training or tuning.',
                     'Prospective packs require separate provenance checks for both models; this flag alone does not prove independence.',
                     'Both-wrong changes may improve one field and regress another; inspect field transitions.',
                     'Only extraction boundaries, not identity normalization or lesson structure.'])
    output.mkdir(parents=True, exist_ok=False)
    save_json(output / 'summary.json', summary)
    save_json(output / 'cases.json', cases)
    counts = summary['transitions']
    lines = ['# Сравнение извлечения', '', f'Тип проверки: {evaluation}. Строк: {summary["cells"]}.', '',
        f'Исправлено: {counts["fixed"]}; новых ошибок: {counts["regressed"]}; '
        f'обе модели правы: {counts["both_correct"]}; '
        f'обе ошибаются: {counts["both_wrong_unchanged"] + counts["both_wrong_changed"]}.', '',
        'Это не автоматический допуск модели. Диагностические данные не дают независимой оценки.', '',
        '| Поле | Исправлено | Ухудшилось | Изменилось, но обе ошибаются |', '|---|---:|---:|---:|']
    for field, count in summary['field_transitions'].items():
        lines.append(f'| {field} | {count["fixed"]} | {count["regressed"]} | {count["both_wrong_changed"]} |')
    for case in cases:
        if case['status'] == 'both_correct':
            continue
        lines += ['', '## ' + case['status'], '', '    ' + case['raw_cell'].replace('\n', '\n    '), '',
                  'По полям: ' + ', '.join(f'{k}: {v}' for k, v in case['field_status'].items())]
    lines += ['', 'Точные ожидаемые и оба предсказанных набора фрагментов — в cases.json. '
              'Метрики precision/recall/F1 и их изменения по полям — в summary.json.']
    (output / 'README.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(counts)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--baseline', type=Path, required=True)
    cli.add_argument('--candidate', type=Path, required=True)
    cli.add_argument('--output', type=Path, required=True)
    cli.add_argument('--packs', action='store_true', help='Inputs are complete review-pack directories')
    args = cli.parse_args()
    run(args.baseline, args.candidate, args.output, args.packs)

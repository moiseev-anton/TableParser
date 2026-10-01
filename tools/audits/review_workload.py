"""Read-only workload report from saved production review runs, not ML diagnostics."""

import argparse
from collections import Counter
from pathlib import Path

from file_utils import read_json, save_json
from file_utils import digest
from review_queue import CONTEXT_FIELDS, item_id


def category(reason):
    if reason in {'unknown_teacher', 'missing_teacher'}:
        return 'teacher'
    if reason == 'unknown_classroom':
        return 'classroom'
    if reason in {'missing_subject','subject_suggestion'}:
        return 'subject'
    if reason.endswith('_catalog_unavailable'):
        return 'catalog'
    if reason == 'conflicting_confirmations':
        return 'confirmation_conflict'
    if reason in {'duplicate_segments', 'multiple_subjects_without_time_marker',
                  'unresolved_parenthesis', 'annotation_duration_needs_review',
                  'ambiguous_annotation', 'annotation_brackets_recovered'}:
        return 'structure_or_annotation'
    return 'other'


def cell_ids(rows):
    return {item_id(row['raw_cell'], {key: str(row[key]) for key in CONTEXT_FIELDS}) for row in rows}


def summarize_items(items):
    reasons, categories, statuses = Counter(), Counter(), Counter()
    for item in items:
        reasons.update(set(item['reasons']))
        categories.update({category(reason) for reason in item['reasons']})
        statuses.update([item.get('status', 'unknown')])
    return dict(cells=len(items), unique_raw=len({i['raw_cell'] for i in items}),
                reasons=dict(reasons.most_common()), categories=dict(categories.most_common()),
                saved_statuses=dict(statuses))


def report(review_root, output):
    runs, latest, hashes = [], {}, {}
    seen_occurrences, seen_surfaces = set(), set()
    for directory in sorted(p for p in review_root.iterdir() if p.is_dir()):
        items = []
        for path in sorted(directory.glob('*.json')):
            if path.name == 'run.json':
                continue
            item = read_json(path)
            if not isinstance(item, dict) or not {'id', 'raw_cell', 'context', 'reasons'} <= item.keys():
                continue
            if item['id'] != item_id(item['raw_cell'], item['context']):
                raise ValueError(f'Changed review identity: {path}')
            hashes[str(path.resolve())] = digest(path)
            item = dict(item, file=str(path.resolve()), last_saved_run=directory.name)
            items.append(item)
            latest[item['id']] = item
        run_path = directory / 'run.json'
        if not items and not run_path.exists():
            continue
        entry = dict(run=directory.name, **summarize_items(items), total_cells=None,
                     total_lessons=None, queued_fraction=None, confirmed_memory_cells=None)
        surfaces={(i['raw_cell'],i['context']['sheet_name'],i['context']['group']) for i in items}
        entry['repeat_occurrences']=sum(i['id'] in seen_occurrences for i in items)
        entry['repeat_raw_group_new_occurrences']=sum(i['id'] not in seen_occurrences and
            (i['raw_cell'],i['context']['sheet_name'],i['context']['group']) in seen_surfaces for i in items)
        entry['new_review_occurrences']=len(items)-entry['repeat_occurrences']-entry['repeat_raw_group_new_occurrences']
        seen_occurrences.update(i['id'] for i in items)
        seen_surfaces.update(surfaces)
        if run_path.exists():
            run = read_json(run_path)
            hashes[str(run_path.resolve())] = digest(run_path)
            rows = run['final_output']
            total = len(cell_ids(rows))
            if not {i['id'] for i in items} <= cell_ids(rows):
                raise ValueError(f'Queue does not match saved run: {directory}')
            entry.update(total_cells=total, total_lessons=len(rows),
                         queued_fraction=len(items)/total if total else None,
                         confirmed_memory_cells=len(cell_ids([r for r in rows if r.get('parse_source') == 'confirmed'])))
            entry['status_cells']={status:len(cell_ids([r for r in rows if r.get('review_status')==status]))
                                   for status in ('parsed','confirmed','needs_review')}
            entry['automatic_rule_cells']=len(cell_ids([r for r in rows if r.get('automatic_review_rule')]))
            entry['automatic_rule_cells_without_review']=len(cell_ids([r for r in rows
                if r.get('automatic_review_rule') and r.get('review_status')!='needs_review']))
        runs.append(entry)
    unique = list(latest.values())
    summary = dict(runs=runs, unique_occurrences=summarize_items(unique),
        queue_appearances=sum(r['cells'] for r in runs),
        input_sha256=hashes,
        limitations=['Counts measure saved review triggers, not actual parser errors or accuracy.',
                     'Categories overlap; totals must not be added. Reasons are not proven root causes.',
                     'Saved statuses may be stale relative to SQLite confirmations; no actionable queue inferred.',
                     'Same contextual ID across runs counts once in unique_occurrences, using its latest saved item.',
                     'Runs overlap and may differ in coverage. No independent trend or time-saved estimate.',
                     'Only production review folders are included, not experimental boundary-review packs.'])
    output.mkdir(parents=True, exist_ok=False)
    save_json(output / 'summary.json', summary)
    save_json(output / 'cases.json', [dict(id=i['id'], raw_cell=i['raw_cell'], context=i['context'],
        reasons=i['reasons'], categories=sorted({category(r) for r in i['reasons']}),
        saved_status=i.get('status', 'unknown'), file=i['file']) for i in unique])
    lines = ['# Нагрузка ручной проверки', '',
        f'Запусков: {len(runs)}; появлений в очередях: {summary["queue_appearances"]}; '
        f'уникальных контекстных записей: {len(unique)}; исходных строк: {summary["unique_occurrences"]["unique_raw"]}.', '',
        'Считаются причины направления на проверку, а не доказанные ошибки. '
        'Одна запись может входить в несколько категорий.', '',
        '| Категория | Уникальных записей |', '|---|---:|']
    lines += [f'| {key} | {count} |' for key, count in summary['unique_occurrences']['categories'].items()]
    lines += ['', '| Запуск | Ячеек | В очереди | Доля | Из памяти подтверждений |', '|---|---:|---:|---:|---:|']
    for run in runs:
        percent = f'{run["queued_fraction"]:.2%}' if run['queued_fraction'] is not None else 'нет данных'
        lines.append(f'| {run["run"]} | {run["total_cells"]} | {run["cells"]} | {percent} | {run["confirmed_memory_cells"]} |')
    lines += ['', 'Категории teacher/classroom/subject обозначают соответствующее поле; '
              'structure_or_annotation — структуру, скобки или примечания; catalog — недоступный '
              'справочник; confirmation_conflict — конфликт подтверждений; other — остальные причины.', '',
              'Статусы JSON могут отставать от подтверждений в БД: этот отчёт не создаёт новую очередь. '
              'Сравниваемые выгрузки перекрываются и имеют разный объём; доля очереди не равна доле ошибок. '
              'Отсутствие категории означает отсутствие такой причины в сохранённых очередях, а не идеальную обработку поля.']
    lines += ['', '## Повторы и автоматические правила', '',
              '| Запуск | Новые | То же занятие повторно | Та же строка/группа на другом занятии | Правило без ревью |',
              '|---|---:|---:|---:|---:|']
    for run in runs:
        lines.append('| '+ ' | '.join(str(run.get(k,'—')) for k in ('run','new_review_occurrences',
            'repeat_occurrences','repeat_raw_group_new_occurrences','automatic_rule_cells_without_review'))+' |')
    lines += ['', 'Повтор означает прежнее появление в очереди, не обязательно прежнее подтверждение. '
              'Срабатывание правила без ревью не является измерением сэкономленного времени.']
    (output / 'README.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(summary['unique_occurrences'])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--reviews', type=Path, default=Path('data/review'))
    cli.add_argument('--output', type=Path, required=True)
    args = cli.parse_args()
    report(args.reviews, args.output)


if __name__ == '__main__':
    main()

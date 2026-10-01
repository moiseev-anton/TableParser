"""Console-only workload summary; no persisted report or database changes."""
import json
from collections import defaultdict

from review_queue import CONTEXT_FIELDS


def cell_key(row):
    return (row['raw_cell'], *(str(row[k]) for k in CONTEXT_FIELDS))


def surface_key(row):
    context=row.get('context',row)
    return (row['raw_cell'],str(context['sheet_name']),str(context['group']))


def lesson_values(row):
    return json.dumps({k:row.get(k,[] if k=='annotations' else 0 if k in ('part','subgroup') else None)
                       for k in ('subject','teacher','classroom','part','subgroup','annotations')},
                      sort_keys=True,ensure_ascii=False)


def summarize(before,after,items,review_root):
    original=defaultdict(list); final=defaultdict(list)
    for row in before: original[cell_key(row)].append(lesson_values(row))
    for row in after: final[cell_key(row)].append(lesson_values(row))
    pending={cell_key(dict(item['context'],raw_cell=item['raw_cell'])) for item in items}
    pending.update(cell_key(r) for r in after if r.get('review_status')=='needs_review')
    total=set(original)|set(final)
    corrected={key for key in total if sorted(original[key])!=sorted(final[key]) and key not in pending}
    targets={surface_key(item) for item in items}
    seen=set(); incomplete=False
    # Called before this run is saved, so the current queue cannot match itself.
    if targets:
        for path in review_root.glob('*/*.json'):
            if path.name=='run.json': continue
            try:
                data=json.loads(path.read_text(encoding='utf-8-sig'))
                if isinstance(data,dict) and {'raw_cell','context','reasons'}<=data.keys():
                    seen.add(surface_key(data))
            except (OSError,ValueError,KeyError,TypeError):
                incomplete=True
    repeated=sum(surface_key(item) in seen for item in {item['id']:item for item in items}.values())
    return dict(cells=len(total),lessons=len(after),automatic_corrections=len(corrected),
                needs_review=len(pending),repeated_review=None if incomplete else repeated)


def print_summary(summary):
    print('\nСводка обработки:')
    print(f"   Обработано ячеек: {summary['cells']} (занятий: {summary['lessons']})")
    print(f"   Исправлено автоматически без ревью: {summary['automatic_corrections']}")
    print(f"   Требуют проверки: {summary['needs_review']}")
    repeated=summary['repeated_review']
    if repeated is None:
        print('   Повторные случаи: не удалось полностью прочитать историю ревью')
    else:
        print(f'   Из них уже встречались в ревью: {repeated}')
    print('   Повтор — та же исходная строка, группа и лист; дата и номер пары могут отличаться.')

"""Prepare weak extraction examples from active confirmations; never train a model."""
import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from difflib import SequenceMatcher
from pathlib import Path

from config.loader import load_yaml
from config.settings import settings
from extraction_dataset import align, occurrences
from extraction_ml import normalized_raw, bio_labels
from file_utils import read_json, save_json, digest


def classify(raw, outputs, known):
    normalized=normalized_raw(raw)
    if normalized in known: return 'seen_training_or_evaluation'
    for other in known:
        matcher=SequenceMatcher(None,normalized,other)
        if matcher.real_quick_ratio()>=.95 and matcher.quick_ratio()>=.95 and matcher.ratio()>=.95:
            return 'near_known_development'
    return 'not_matched_requires_review'


def semantic_output(lessons):
    """Ignore diagnostics only; preserve all other values and lesson ordering."""
    return [{k: v for k, v in lesson.items() if k != 'diagnostics'} for lesson in lessons]


def align_confirmed(raw, lessons, swaps):
    # An alias contained inside an exact value is not a competing boundary.
    filtered = {kind: {source: target for source, target in aliases.items()
                       if not occurrences(raw, target)}
                for kind, aliases in swaps.items() if isinstance(aliases, dict)}
    return align(raw, lessons, filtered)


def review_category(lessons, issues):
    if len(lessons) != 1:
        return 'structure_requires_separate_schema'
    if issues and all(issue.get('reason') == 'not_found' for issue in issues):
        return 'literal_value_differs_from_confirmed'
    return 'boundary_review' if issues else 'weak_literal_alignment'


def prepare(output):
    config=read_json(settings.CONFIG_DIR/'extraction_proposals.json')
    model_dir=(settings.BASE_DIR/config['model']).parent
    paths=[model_dir/'training_manifest.json',model_dir/'predictions.json',
           settings.BASE_DIR/'tests/fixtures/reported_lesson_cases.json']
    known=set()
    for path in paths:
        for row in read_json(path):
            if row.get('raw_cell'): known.add(normalized_raw(row['raw_cell']))
    with closing(sqlite3.connect(settings.KNOWLEDGE_DB.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        records=[dict(id=r[0],raw=r[1],context=json.loads(r[2]),output=json.loads(r[3])) for r in db.execute(
            'SELECT id,raw_cell,context,output FROM confirmed_corrections WHERE id NOT IN '
            '(SELECT correction_id FROM correction_revocations)')]
    grouped=defaultdict(list)
    for record in records: grouped[record['raw']].append(record)
    swaps=load_yaml(settings.SWAPS_FILE,default={})
    cases=[]
    for raw,group in sorted(grouped.items()):
        # Context-dependent outputs are not flattened into one supposed ground truth.
        variants={json.dumps(semantic_output(r['output']),sort_keys=True,ensure_ascii=False) for r in group}
        provenance=classify(raw,variants,known)
        if len(variants)!=1:
            cases.append(dict(raw_cell=raw,cohort=provenance,status='context_dependent_outputs',sources=group))
            continue
        lessons=json.loads(next(iter(variants)))
        spans,issues=align_confirmed(raw,lessons,swaps)
        status='needs_span_review'
        if not issues and len(lessons)==1:
            try:
                bio_labels(raw,spans)
                status='weak_candidate'
            except (ValueError,KeyError,TypeError) as error:
                issues.append(dict(reason='bio_validation',message=str(error)))
        cases.append(dict(raw_cell=raw,cohort=provenance,status=status,lessons=lessons,
            spans=spans,issues=issues,sources=group,span_status='not_human_verified',
            review_category=review_category(lessons,issues)))
    output.mkdir(parents=True,exist_ok=False)
    save_json(output/'cases.json',cases)
    summary=dict(confirmations=len(records),unique_raw=len(cases),
        statuses=dict(Counter(r['status'] for r in cases)),cohorts=dict(Counter(r['cohort'] for r in cases)),
        review_categories=dict(Counter(r.get('review_category','conflicting_values') for r in cases)),
        input_sha256={str(p):digest(p) for p in paths},model_sha256=config['model_sha256'],
        automatic_training=False,limitations=['Confirmed values do not establish literal character spans.',
            'Unmatched strings are not a verified independent test: earlier experiments may have seen them.',
            'Near-match threshold 0.95 is a diagnostic filter, not a proof of no leakage.',
            'Weak candidates require review; canonical text is never inserted into raw_cell.'])
    save_json(output/'summary.json',summary)
    lines=['# Разбор подготовки разметки', '',
           'Это не очередь review-confirm. Подтверждения значений сохранены; границы ещё не проверены.', '',
           'Технические diagnostics не участвуют в сравнении результатов; оригиналы сохранены в sources.', '']
    for category in sorted({r.get('review_category','conflicting_values') for r in cases}):
        lines.extend(['## '+category, ''])
        for case in cases:
            if case.get('review_category','conflicting_values') != category:
                continue
            lines.append('- '+case['raw_cell'])
            for issue in case.get('issues',[]):
                if issue.get('reason') == 'not_found':
                    lines.append('  - '+issue['field']+': подтверждено «'+str(issue['value'])+'», требуется буквальный фрагмент.')
        lines.append('')
    (output/'README.md').write_text('\n'.join(lines),encoding='utf-8')
    print(summary)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--output',type=Path,required=True)
    prepare(cli.parse_args().output)

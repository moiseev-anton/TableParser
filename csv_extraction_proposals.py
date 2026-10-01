"""Reviewed single-lesson extraction proposals; no automatic confirmation."""
import copy
import json
from pathlib import Path

from config.settings import settings
from review_queue import CONTEXT_FIELDS, item_id, proposed

POLICY = 'single_lesson_extraction_v1'
ALLOWED = {'missing_subject','missing_teacher','unknown_teacher','unknown_classroom',
           'unresolved_classroom','unresolved_parenthesis','ambiguous_annotation',
           'annotation_brackets_recovered','classroom_brackets_recovered'}


def load_predictor(config_path):
    from file_utils import digest
    config=json.loads(Path(config_path).read_text(encoding='utf-8'))
    if not config.get('enabled'): return None, None
    path=(settings.BASE_DIR/config['model']).resolve()
    if not path.is_relative_to(settings.BASE_DIR/'data'/'extraction_ml'):
        raise ValueError('Extraction model must belong to the local extraction directory')
    if digest(path)!=config['model_sha256']:
        raise ValueError('Extraction model checksum differs')
    for name,expected in config['decoder_sha256'].items():
        code=(settings.BASE_DIR/name).resolve()
        if not code.is_relative_to(settings.BASE_DIR) or digest(code)!=expected:
            raise ValueError('Extraction decoder checksum differs')
    from extraction_predictor import predictor
    return predictor(path),config['model_sha256']


def candidate(raw, old, spans, ctx):
    from extraction_ml import bio_labels
    from extraction_value_metrics import value_span
    from lesson_annotations import extract_annotations
    bio_labels(raw,spans)  # Reject incomplete coverage and invalid offsets.
    if any(s['field'] in ('part','subgroup') for s in spans):
        raise ValueError('Time/group markers require structural review')
    result=copy.deepcopy(old)
    for field in ('subject','teacher','classroom'):
        found=[s for s in spans if s['field']==field]
        if len(found)>1: raise ValueError('Multiple entities require structural review')
        result[field]=value_span(raw,found[0])['text'] if found else None
    if not result['subject']: raise ValueError('Missing extracted subject')
    if (result['teacher'] or '').casefold().strip()=='вакансия':
        raise ValueError('Vacancy marker needs a separate policy')
    for field,service in [('teacher',ctx.teacher_service),('classroom',ctx.classroom_service)]:
        if old.get(field) and service and service.repo.is_exists(old[field]) and result[field]!=old[field]:
            raise ValueError('Would replace an already known '+field)
    notes=[]
    for s in spans:
        if s['field']!='annotation': continue
        remaining,parsed,_=extract_annotations(s['text'])
        if remaining or not parsed: raise ValueError('Unsupported annotation surface')
        notes.extend(parsed)
    result['annotations']=notes
    return result


def prefill(lessons, items, ctx, *, predict=None, model_sha256=None, config_path=None):
    result=copy.deepcopy(lessons)
    indexed={}
    for row in result:
        indexed.setdefault(item_id(row['raw_cell'],{k:str(row[k]) for k in CONTEXT_FIELDS}),[]).append(row)
    eligible=[]
    for item in items:
        rows=indexed.get(item['id'],[])
        if (len(rows)!=1 or item.get('status')!='pending' or item.get('prior_confirmation_proposal')
            or 'teacher_vacancy' in rows[0].get('diagnostics',[])
            or rows[0].get('review_status')!='needs_review' or rows[0].get('parse_source')!='parser'
            or not set(item['reasons']) <= ALLOWED or '/' in item['raw_cell']
            or rows[0].get('part',0) or rows[0].get('subgroup',0)):
            continue
        eligible.append((item,rows[0]))
    if not eligible: return result
    if predict is None:
        try:
            predict,model_sha256=load_predictor(config_path or settings.CONFIG_DIR/'extraction_proposals.json')
        except (OSError,ValueError,KeyError,TypeError,ImportError) as error:
            print(f'Предложения извлечения ML недоступны: {error}')
            for item,_ in eligible:
                item['extraction_proposal']=dict(status='unavailable',reason=str(error))
            return result
    if predict is None: return result
    cache={}
    applied=0
    for item,row in eligible:
        raw=item['raw_cell']
        try:
            if raw not in cache: cache[raw]=predict(raw)
            next_row=candidate(raw,row,cache[raw],ctx)
        except (ValueError,TypeError,KeyError,IndexError) as error:
            item['extraction_proposal']=dict(status='rejected',reason=str(error),model_sha256=model_sha256)
            continue
        fields=[f for f in ('subject','teacher','classroom','annotations') if row.get(f)!=next_row.get(f)]
        if not fields: continue
        original=proposed([row])
        row.update({f:next_row[f] for f in fields})
        row.update(parse_source='extraction_ml_proposal',review_status='needs_review',
            extraction_original=json.dumps(original,ensure_ascii=False),
            extraction_model_sha256=model_sha256,extraction_proposal_policy=POLICY,
            extraction_proposal_reason='Проверьте извлечение: '+', '.join(fields))
        item['decision']['lessons']=proposed([row])
        item['extraction_proposal']=dict(status='applied_for_review',changed_fields=fields,
            original=original,lessons=proposed([row]),model_sha256=model_sha256,policy=POLICY,
            automatic_confirmation=False)
        applied+=1
    print(f'Предложения извлечения ML: {applied}; проверено одиночных ячеек: {len(eligible)}')
    return result

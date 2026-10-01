"""Catalog-backed visual alphabet matching; never rewrite raw text or confirm."""
import copy
import hashlib
import json

from review_queue import CONTEXT_FIELDS, item_id, proposed

POLICY = 'classroom_visual_letters_v1'
# Only visually matching letters; no transliteration, digit substitutions or case folding.
TRANSLATION = str.maketrans(dict(zip('ABCEHKMOPTXYaceopxy', 'АВСЕНКМОРТХУасеорху')))


def visual_key(value):
    return value.translate(TRANSLATION)


def build_index(catalog):
    exact, visual = set(), {}
    for row in catalog:
        exact.add(row.title)
        visual.setdefault(visual_key(row.title), []).append(row)
    return exact, visual


def choose(value, catalog=None, *, index=None):
    exact, visual = index if index is not None else build_index(catalog)
    if not value or value in exact:
        return dict(status='unchanged', candidates=[])
    matches=visual.get(visual_key(value), [])
    return dict(status='proposal' if len(matches)==1 else 'ambiguous' if matches else 'unknown',
                candidates=[dict(id=r.id,title=r.title) for r in matches])


def prefill(lessons, items, ctx):
    result=copy.deepcopy(lessons)
    service=getattr(ctx,'classroom_service',None)
    if service is None: return result
    catalog=service.repo.items
    index=build_index(catalog)
    sha=hashlib.sha256(json.dumps(sorted((r.id,r.title) for r in catalog),ensure_ascii=False).encode()).hexdigest()
    indexed={}
    for row in result:
        indexed.setdefault(item_id(row['raw_cell'],{k:str(row[k]) for k in CONTEXT_FIELDS}),[]).append(row)
    for item in items:
        rows=indexed.get(item['id'],[])
        if item.get('status')!='pending' or 'conflicting_confirmations' in item['reasons']:
            continue
        evidence=[]
        for row in rows:
            if row.get('review_status')!='needs_review': continue
            suggestion=choose(row.get('classroom'),index=index)
            if suggestion['status']=='unchanged': continue
            entry=dict(suggestion,original=row.get('classroom'),part=row.get('part',0),
                       subgroup=row.get('subgroup',0),policy=POLICY,catalog_sha256=sha)
            evidence.append(entry)
            row['classroom_proposal']=json.dumps(entry,ensure_ascii=False)
            if suggestion['status']=='proposal':
                row['classroom']=suggestion['candidates'][0]['title']
        if evidence:
            item['classroom_proposals']=evidence
            item['decision']['lessons']=proposed(rows)
    return result

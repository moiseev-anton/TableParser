"""Canonicalize complete names by unique catalog formatting, never infer initials."""
import copy
from collections import defaultdict
from teacher_names import full_name_key

POLICY='teacher_catalog_format_v1'


def key(name):
    parsed=full_name_key(name)
    return tuple(part.replace('ё','е') for part in parsed) if parsed else None


def canonicalize(rows,repo):
    if repo is None: return rows
    index=defaultdict(list)
    exact=set()
    for teacher in repo.items:
        exact.add(teacher.short_name)
        normalized=key(teacher.short_name)
        if normalized is not None: index[normalized].append(teacher)
    result=copy.deepcopy(rows)
    for row in result:
        source=row.get('teacher')
        if not source or source in exact: continue
        matches=index.get(key(source),[])
        if len(matches)!=1: continue
        row['teacher_original']=source
        row['teacher']=matches[0].short_name
        rules=[r for r in row.get('automatic_review_rule','').split(';') if r]
        row['automatic_review_rule']=';'.join(dict.fromkeys(rules+[POLICY]))
    return result

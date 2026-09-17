"""Controlled teacher-surface augmentation of weak training spans only."""

from extraction_ml import bio_labels
from teacher_names import FULL_NAME
from extraction_v2 import remove_fields
import re
import hashlib


def name_variants(row):
    teachers = [s for s in row['spans'] if s['field'] == 'teacher']
    if len(teachers) != 1:
        return []
    teacher = teachers[0]
    match = FULL_NAME.fullmatch(teacher['text'])
    if not match:
        return []
    alternatives = [('surname_only', match[1]), ('lowercase_surname_only', match[1].lower())]
    if teacher['text'].endswith('.'):
        alternatives += [('missing_final_dot', teacher['text'][:-1]),
                         ('duplicate_final_dot', teacher['text'] + '.')]
    results = []
    for kind, surface in alternatives:
        start, end = teacher['start'], teacher['end']
        raw = row['raw_cell'][:start] + surface + row['raw_cell'][end:]
        delta = len(surface) - (end - start)
        spans = []
        for span in row['spans']:
            if span is teacher:
                a, b = start, start + len(surface)
            elif span['end'] <= start:
                a, b = span['start'], span['end']
            elif span['start'] >= end:
                a, b = span['start'] + delta, span['end'] + delta
            else:
                raise ValueError('Teacher overlaps another field')
            spans.append(dict(field=span['field'], start=a, end=b, text=raw[a:b]))
        variant = dict(row, id=row['id'] + ':' + kind, parent_id=row['id'],
                       augmentation=kind, raw_cell=raw, spans=spans)
        bio_labels(raw, spans)
        results.append(variant)
    return results


def bare_name_variants(row):
    """Combine missing initials with absent room/notes, retaining original names."""
    base = remove_fields(row, {'classroom', 'annotation', 'part', 'subgroup'})
    results = []
    for variant in name_variants(base):
        if variant['augmentation'] not in {'surname_only', 'lowercase_surname_only'}:
            continue
        kind = 'bare_' + variant['augmentation']
        results.append(dict(variant, id=row['id'] + ':' + kind,
                            parent_id=row['id'], augmentation=kind))
    return results


def negative_name_variants(row):
    """Counterexamples: capitalization of a subject word is not a teacher label."""
    base = remove_fields(row, {'teacher','classroom','annotation','part','subgroup'})
    subjects = [s for s in base['spans'] if s['field']=='subject']
    if len(subjects)!=1:
        return []
    words = list(re.finditer(r'[А-ЯЁа-яё]{4,}', subjects[0]['text']))
    if not words:
        return []
    word=words[-1]
    start=subjects[0]['start']+word.start()
    end=subjects[0]['start']+word.end()
    result=[]
    for kind, text in [('subject_final_uppercase',word[0].upper()),('subject_final_capitalized',word[0].capitalize())]:
        raw=base['raw_cell'][:start]+text+base['raw_cell'][end:]
        assert len(raw)==len(base['raw_cell'])
        spans=[dict(s,text=raw[s['start']:s['end']]) for s in base['spans']]
        variant=dict(base,id=row['id']+':'+kind,parent_id=row['id'],augmentation=kind,raw_cell=raw,spans=spans)
        bio_labels(raw,spans)
        result.append(variant)
    return result


def vacancy_variant(row):
    """Synthetic missing-teacher marker, following the reviewed subject convention.

    The marker vocabulary is deliberately taken from a known development error;
    this is supervised domain augmentation, not an independent test discovery.
    """
    base = remove_fields(row, {'teacher','classroom','annotation','part','subgroup'})
    subjects = [s for s in base['spans'] if s['field']=='subject']
    if len(subjects)!=1 or not base['raw_cell'].strip():
        return []
    subject=subjects[0]
    if subject['start']!=0 or subject['end']!=len(base['raw_cell']):
        return []
    index=int(hashlib.sha256(row['id'].encode()).hexdigest()[:8],16)
    marker=('ВАКАНСИЯ','Вакансия','вакансия')[index % 3]
    separator=' ' if index % 2 else '. '
    raw=base['raw_cell'].rstrip('. ')+separator+marker
    variant=dict(base,id=row['id']+':vacancy',parent_id=row['id'],augmentation='subject_vacancy',
                 raw_cell=raw,spans=[dict(field='subject',start=0,end=len(raw),text=raw)])
    bio_labels(raw,variant['spans'])
    return [variant]

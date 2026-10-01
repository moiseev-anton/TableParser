"""Exploratory subject candidates; never rewrites lessons or asserts canonical names."""
import argparse
import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from difflib import SequenceMatcher
from pathlib import Path

from classroom_proposals import visual_key
from config.loader import load_yaml
from config.settings import settings
from file_utils import save_json
from lesson_annotations import extract_annotations


def clean_index(index):
    """Strip only recognized notes; preserve each original spelling and evidence."""
    entries=defaultdict(lambda:dict(variants=[]))
    mapping={}
    for original,evidence in index.entries.items():
        subject,notes,diagnostics=extract_annotations(original)
        subject=subject or original
        mapping[original]=subject
        entries[subject]['variants'].append(dict(original=original,annotations=notes,
                                                diagnostics=diagnostics,evidence=evidence))
    aliases=defaultdict(set)
    for source,target in index.aliases.items():
        a,b=mapping.get(source,source),mapping.get(target,target)
        if a!=b: aliases[a].add(b)
    conflicts={a:sorted(b) for a,b in aliases.items() if len(b)>1}
    return SubjectIndex(dict(entries),{a:next(iter(b)) for a,b in aliases.items() if len(b)==1}), conflicts


def module_code(value):
    match=re.match(r'(?i)\s*(МДК|ПМ|ПП|УП|ОУД|ОП|ЕН|ОГСЭ)\.?\s*(\d+(?:\.\d+)*)',value)
    return (match[1].upper(),match[2]) if match else None


def key(value):
    return ' '.join(visual_key(value).casefold().split())


class SubjectIndex:
    def __init__(self, entries, aliases):
        self.entries=entries
        self.aliases=aliases
        self.keys={name:key(name) for name in entries}
        self.visual=defaultdict(list)
        for name in entries: self.visual[self.keys[name]].append(name)

    def candidates(self, query, *, exclude_self=False):
        if query in self.entries and not exclude_self:
            return dict(status='exact', candidates=[dict(subject=query, basis='exact')])
        target=self.aliases.get(query)
        if target and target!=query:
            return dict(status='alias', candidates=[dict(subject=target,basis='explicit_alias')])
        query_key=key(query)
        matches=[n for n in self.visual.get(query_key,[]) if n!=query]
        if matches:
            return dict(status='visual_candidates', candidates=[dict(subject=n,basis='visual_key') for n in matches])
        code=module_code(query)
        ranked=[]
        for name in self.entries:
            if name==query: continue
            other=module_code(name)
            if code and other and code!=other: continue
            matcher=SequenceMatcher(None,query_key,self.keys[name])
            if matcher.real_quick_ratio()<.88 or matcher.quick_ratio()<.88: continue
            score=matcher.ratio()
            if score>=.88: ranked.append(dict(subject=name,basis='spelling_similarity',score=score))
        ranked.sort(key=lambda r:(-r['score'],r['subject']))
        return dict(status='spelling_candidates' if ranked else 'unknown',candidates=ranked[:5])


def collect(db_path, swaps):
    entries=defaultdict(lambda:defaultdict(set))
    with closing(sqlite3.connect(db_path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        for ident,output in db.execute('SELECT id,output FROM observations'):
            for lesson in json.loads(output):
                if lesson.get('subject'): entries[lesson['subject']]['observations'].add(ident)
        for ident,output in db.execute('SELECT id,output FROM confirmed_corrections WHERE id NOT IN '
                                      '(SELECT correction_id FROM correction_revocations)'):
            for lesson in json.loads(output):
                if lesson.get('subject'): entries[lesson['subject']]['confirmations'].add(ident)
    aliases=swaps.get('subjects',{})
    for source,target in aliases.items():
        entries[source]['alias_sources'].add(source)
        entries[target]['alias_targets'].add(source)
    return SubjectIndex({n:{k:sorted(v) for k,v in sources.items()} for n,sources in entries.items()},aliases)


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--output',type=Path,required=True)
    args=cli.parse_args()
    index=collect(settings.KNOWLEDGE_DB,load_yaml(settings.SWAPS_FILE,default={}))
    original_count=len(index.entries)
    index,conflicts=clean_index(index)
    args.output.mkdir(parents=True,exist_ok=False)
    save_json(args.output/'inventory.json',index.entries)
    save_json(args.output/'alias_conflicts.json',conflicts)
    pairs=[dict(query=n,**index.candidates(n,exclude_self=True)) for n in sorted(index.entries)]
    save_json(args.output/'candidates.json',[r for r in pairs if r['candidates']])
    from collections import Counter
    summary=dict(original_names=original_count,names=len(index.entries),alias_conflicts=len(conflicts),
        stripped_variants=sum(bool(v['annotations']) for e in index.entries.values() for v in e['variants']),
        candidate_types=dict(Counter(r['status'] for r in pairs)),
        with_candidates=sum(bool(r['candidates']) for r in pairs),
        automatic_application=False,limitations=['Observed spellings are not canonical truth.',
        'Self-match excluded only for diagnostics; scores are not probabilities.',
        'No direction chosen from frequency; semantic equivalence is unverified.'])
    save_json(args.output/'summary.json',summary)
    print(summary)


if __name__=='__main__': main()

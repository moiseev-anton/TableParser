"""Review-only subject suggestions restricted to explicit target names."""
import argparse
import re
from difflib import SequenceMatcher
from pathlib import Path

from config.loader import load_yaml
from config.settings import settings
from file_utils import read_json, save_json
from subject_candidates import collect, clean_index, key, module_code
from subject_policy import SubjectPolicy


def compatible(query, target):
    # Code omission, different codes and added/deleted words require separate review.
    if module_code(query)!=module_code(target): return False
    a,b=re.findall(r'\w+',key(query)),re.findall(r'\w+',key(target))
    return len(a)==len(b) and all(x==y or SequenceMatcher(None,x,y).ratio()>=.75
                                 for x,y in zip(a,b))


class SubjectSuggestions:
    def __init__(self, policy):
        self.policy=policy
        self.targets={}
        self.aliases={}
        for name in policy.canonical:
            if policy.candidates(name)['status']=='confirmed_name':
                self.targets[name]='owner_confirmation'
        for source,target in policy.observed.aliases.items():
            if (source==target or frozenset((source,target)) in policy.distinct
                or (target in policy.observed.aliases and policy.observed.aliases[target]!=target)):
                continue
            if source in policy.targets and policy.targets[source]!={target}: continue
            if target in policy.targets and policy.targets[target]!={target}: continue
            self.aliases[source]=target
            self.targets.setdefault(target,'configured_alias_target')
        self.keys={n:key(n) for n in self.targets}

    def suggest(self, query):
        base=dict(original=query,automatic_application=False)
        if query in self.policy.targets:
            result=self.policy.candidates(query)
            return dict(base,**result)
        if query in self.aliases:
            target=self.aliases[query]
            return dict(base,status='review_suggestion',candidates=[dict(subject=target,
                basis='configured_alias',authority=self.targets[target])])
        if query in self.targets:
            return dict(base,status='known_target',candidates=[])
        candidates=[]
        q=key(query)
        for target in self.targets:
            if frozenset((query,target)) in self.policy.distinct: continue
            visual=q==self.keys[target]
            if not visual and not compatible(query,target): continue
            score=SequenceMatcher(None,q,self.keys[target]).ratio()
            if score<.88: continue
            candidates.append(dict(subject=target,basis='visual_key' if visual else 'spelling_similarity',
                authority=self.targets[target],score=score))
        candidates.sort(key=lambda c:(-c['score'],c['subject']))
        return dict(base,status='review_suggestion' if candidates else 'unknown',candidates=candidates[:5])


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--pairs',type=Path,required=True)
    cli.add_argument('--output',type=Path,required=True)
    args=cli.parse_args()
    index,_=clean_index(collect(settings.KNOWLEDGE_DB,load_yaml(settings.SWAPS_FILE,default={})))
    engine=SubjectSuggestions(SubjectPolicy(index,read_json(args.pairs)))
    results=[engine.suggest(n) for n in sorted(index.entries)]
    args.output.mkdir(parents=True,exist_ok=False)
    save_json(args.output/'targets.json',engine.targets)
    save_json(args.output/'suggestions.json',results)
    from collections import Counter
    summary=dict(targets=len(engine.targets),statuses=dict(Counter(r['status'] for r in results)),
        automatic_application=False,limitations=['Diagnostic replay on known archive; not independent accuracy.',
            'Configured targets are owner-maintained aliases, not newly verified labels.',
            'Lexical guards do not prove semantic equivalence. CSV unchanged.'])
    save_json(args.output/'summary.json',summary)
    print(summary)

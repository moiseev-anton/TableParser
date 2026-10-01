"""Explicit subject decisions layered over observed spellings; no automatic aliases."""
from collections import defaultdict


class SubjectPolicy:
    def __init__(self, observed, pairs):
        self.observed=observed
        self.targets=defaultdict(set)
        self.sources=defaultdict(set)
        self.distinct=set()
        self.canonical=set()
        for pair in pairs:
            d=pair['decision']
            if d.get('label_type')=='extraction_error': continue
            a,b=pair['left'],pair['right']
            if d.get('relation')=='different':
                self.distinct.add(frozenset((a,b)))
            elif (d.get('relation')=='same' and d.get('canonical_status')=='confirmed'
                  and d.get('preferred_subject')):
                target=d['preferred_subject']
                self.canonical.add(target)
                for name in (a,b,target):
                    self.targets[name].add(target)
                    self.sources[name].add(pair['id'])

    def candidates(self, query, *, exclude_self=False):
        targets=self.targets.get(query,set())
        if targets:
            # Do not resolve chains, contradictory targets or negative pairs silently.
            if len(targets)!=1:
                return dict(status='confirmation_conflict',candidates=[])
            target=next(iter(targets))
            if (frozenset((query,target)) in self.distinct
                or self.targets.get(target,{target})!={target}
                or any(query in pair and self.targets.get(next(iter(pair-{query})),set()) & targets
                       for pair in self.distinct if len(pair)==2)):
                return dict(status='confirmation_conflict',candidates=[])
            return dict(status='confirmed_name' if target==query else 'confirmed_correction',
                candidates=[dict(subject=target,basis='owner_confirmation',
                                 confirmation_ids=sorted(self.sources[query]))])
        result=self.observed.candidates(query,exclude_self=exclude_self)
        candidates=[dict(c,authority='observed_candidate') for c in result['candidates']
                    if frozenset((query,c['subject'])) not in self.distinct]
        if result['status']=='exact':
            return dict(status='observed_exact',candidates=candidates)
        return dict(status=result['status'] if candidates else 'unknown',candidates=candidates)

    def inventory(self):
        return dict(observed_names=sorted(self.observed.entries),canonical_names=sorted(self.canonical),
            corrections={k:sorted(v) for k,v in self.targets.items()},
            provenance={k:sorted(v) for k,v in self.sources.items()},
            distinct_pairs=sorted(sorted(p) for p in self.distinct),automatic_application=False)

"""Conservative scoped reuse of explicit spelling corrections, without ML."""
from difflib import SequenceMatcher

from subject_candidates import key
from subject_suggestions import compatible
from teacher_ml import identity

POLICY = 'verified_subject_spelling_v1'


def choose(index, subject, context, policy):
    scope = (context['sheet_name'], context['group'])
    records = index.get((*scope, subject), [])
    if not records or any(r.get('status') != 'accepted_candidate' for r in records):
        return None
    targets = {r.get('final') for r in records}
    if len(targets) != 1:
        return None
    target = next(iter(targets))
    if not target or target == subject or not compatible(subject, target):
        return None
    if SequenceMatcher(None, key(subject), key(target)).ratio() < .88:
        return None
    if frozenset((subject, target)) in policy.distinct:
        return None
    for name in (subject, target):
        if name in policy.targets:
            decision = policy.candidates(name)
            if decision['status'] not in ('confirmed_name', 'confirmed_correction'):
                return None
            if {c['subject'] for c in decision['candidates']} != {target}:
                return None
        # No correction chains: a target with a different reviewed final is unsafe.
    if any(r.get('final') != target or r.get('status') == 'unresolved_structure'
           for r in index.get((*scope, target), [])):
        return None
    evidence = [r for r in records if identity(r['context']) != identity(context)]
    if not evidence:
        return None
    return dict(original=subject, subject=target,
                confirmation_ids=sorted({r['confirmation_id'] for r in evidence}), policy=POLICY)

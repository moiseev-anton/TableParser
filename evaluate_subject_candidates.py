"""Evaluate candidate retrieval against owner-reviewed pairs, without applying labels."""
import argparse
from collections import Counter
from pathlib import Path

from config.loader import load_yaml
from config.settings import settings
from file_utils import digest, read_json, save_json
from subject_candidates import collect, clean_index


def evaluate(index, pairs):
    results=[]
    for pair in pairs:
        decision=pair['decision']
        if decision.get('label_type')=='extraction_error':
            results.append(dict(id=pair['id'],status='excluded_extraction_error'))
            continue
        relation=decision.get('relation')
        if relation not in ('same','different') or (relation=='same' and
            (decision.get('canonical_status')!='confirmed' or not decision.get('preferred_subject'))):
            results.append(dict(id=pair['id'],status='excluded_unresolved'))
            continue
        target=decision.get('preferred_subject')
        for side,other in [('left','right'),('right','left')]:
            query=pair[side]
            if relation=='same' and query==target: continue
            modes={}
            for mode,exclude in [('normal',False),('discovery',True)]:
                proposal=index.candidates(query,exclude_self=exclude)
                names=[r['subject'] for r in proposal['candidates']]
                modes[mode]=dict(proposal,verdict=('target_found' if target in names else 'target_missing')
                    if relation=='same' else ('different_subject_proposed' if pair[other] in names else 'different_subject_filtered'))
            results.append(dict(id=pair['id'],query=query,relation=relation,expected=target,
                                other=pair[other],modes=modes,status='evaluated'))
    summary={mode:dict(Counter(r['modes'][mode]['verdict'] for r in results if r['status']=='evaluated'))
             for mode in ('normal','discovery')}
    summary['excluded']=dict(Counter(r['status'] for r in results if r['status']!='evaluated'))
    return results,summary


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--pairs',type=Path,required=True)
    cli.add_argument('--output',type=Path,required=True)
    cli.add_argument('--reviewed-policy',action='store_true',help='Replay explicit decisions, not independent evaluation')
    args=cli.parse_args()
    index,conflicts=clean_index(collect(settings.KNOWLEDGE_DB,load_yaml(settings.SWAPS_FILE,default={})))
    pairs=read_json(args.pairs)
    if args.reviewed_policy:
        from subject_policy import SubjectPolicy
        index=SubjectPolicy(index,pairs)
    cases,summary=evaluate(index,pairs)
    summary.update(labels_sha256=digest(args.pairs),alias_conflicts=conflicts,
        limitations=['Known diagnostic labels, not independent accuracy.',
                     'Explicit decision replay, NOT generalization accuracy.' if args.reviewed_policy
                     else 'Labels are used for scoring only, not added to aliases.',
                     'Existing explicit aliases can overlap evaluation labels.',
                     'Pair directions are not independent examples; retrieval is not final correction.'])
    args.output.mkdir(parents=True,exist_ok=False)
    if args.reviewed_policy: save_json(args.output/'policy.json',index.inventory())
    save_json(args.output/'cases.json',cases)
    save_json(args.output/'summary.json',summary)
    print(summary)

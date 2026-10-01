"""Unlabelled subject diagnostics outside reviewed surfaces, not accuracy scoring."""
import argparse
from collections import Counter
from pathlib import Path

from config.loader import load_yaml
from config.settings import settings
from file_utils import read_json, save_json, digest
from subject_candidates import collect, clean_index, key
from subject_policy import SubjectPolicy


def audit(index, pairs):
    excluded={key(name) for p in pairs for name in
              (p['left'],p['right'],p['decision'].get('preferred_subject','')) if name}
    policy=SubjectPolicy(index,pairs)
    rows=[]
    for query in sorted(index.entries):
        if key(query) in excluded: continue
        normal=policy.candidates(query)
        proposal=policy.candidates(query,exclude_self=True)
        rows.append(dict(query=query,normal=normal,discovery=proposal,
            ambiguous=len(proposal['candidates'])>1,
            targets_reviewed_name=any(c['subject'] in policy.canonical for c in proposal['candidates']),
            evidence=index.entries[query]))
    summary=dict(total_names=len(index.entries),evaluated_names=len(rows),
        excluded_names=len(index.entries)-len(rows),
        normal_status=dict(Counter(r['normal']['status'] for r in rows)),
        discovery_status=dict(Counter(r['discovery']['status'] for r in rows)),
        multiple_candidates=sum(r['ambiguous'] for r in rows),
        targets_reviewed_name=sum(r['targets_reviewed_name'] for r in rows),
        automatic_application=False,accuracy=None,
        limitations=['Unlabelled diagnostics, not independent accuracy.',
            'Reviewed names, preferred targets and visual-key equivalents excluded as queries.',
            'Archive and swaps still supply candidates; reviewed names may be targets.',
            'No automatic selection between multiple candidates or inferred truth from frequency.'])
    return rows,summary


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--pairs',type=Path,required=True)
    cli.add_argument('--output',type=Path,required=True)
    args=cli.parse_args()
    index,_=clean_index(collect(settings.KNOWLEDGE_DB,load_yaml(settings.SWAPS_FILE,default={})))
    rows,summary=audit(index,read_json(args.pairs))
    summary['labels_sha256']=digest(args.pairs)
    args.output.mkdir(parents=True,exist_ok=False)
    save_json(args.output/'cases.json',rows)
    save_json(args.output/'summary.json',summary)
    print(summary)


if __name__=='__main__': main()

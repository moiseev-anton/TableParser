"""Resolve audit exclusions without turning inferred spans into human labels."""
import argparse
import re
from collections import Counter
from pathlib import Path

from config.settings import settings
from csv_extraction_proposals import load_predictor
from file_utils import read_json,save_json,digest
from prepare_literal_pairs import propose
from tools.audits.extraction_error_mining import signature


def difference_kind(literal,target):
    compact=lambda s: re.sub(r'[\s.]','',s).casefold()
    return 'formatting_only' if compact(literal)==compact(target) else 'value_correction'


def report(source, confirmation, output):
    review=read_json(confirmation)
    if digest(settings.BASE_DIR/review['source'])!=review['source_sha256']:
        raise ValueError('Reviewed source changed')
    verified={r['raw_cell']:r for r in review['records']}
    predict,model_hash=load_predictor(settings.CONFIG_DIR/'extraction_proposals.json')
    if predict is None: raise ValueError('Model unavailable')
    results=[]
    for case in read_json(source):
        if case['reason']!='requires_literal_alignment': continue
        pair,error=propose(case)
        row=dict(raw_cell=case['raw_cell'],sources=case['sources'],pair=pair,unresolved=error,
                 training_eligible=False)
        if pair:
            old=verified.get(case['raw_cell'])
            verified_match=old and old['boundary_status']=='human_verified' and all(
                old[k]==pair[k] for k in ('field','start','end','literal','confirmed_value'))
            row['boundary_status']='human_verified_pair_only' if verified_match else 'weak_unreviewed'
            row['kind']='previously_verified' if verified_match else difference_kind(pair['literal'],pair['confirmed_value'])
            predicted=predict(case['raw_cell'])
            row['predicted_spans']=predicted
            row['entity_disagreement']=signature(case['raw_cell'],pair['literal_spans'])!=signature(case['raw_cell'],predicted)
        else:
            row['kind']='unresolved'
        results.append(row)
    output.mkdir(parents=True,exist_ok=False)
    save_json(output/'cases.json',results)
    summary=dict(cases=len(results),kinds=dict(Counter(r['kind'] for r in results)),
                 entity_disagreements=sum(r.get('entity_disagreement',False) for r in results),
                 model_sha256=model_hash,input_sha256={str(p):digest(p) for p in (source,confirmation)},
                 limitations=['Only previously displayed exact pairs inherit human boundary status.',
                              'Remaining boundaries inferred from unclaimed intervals, not human ground truth.',
                              'No training or production changes.'])
    save_json(output/'summary.json',summary)
    lines=['# Разбор исключений буквального выравнивания','',str(summary['kinds']),'']
    for kind in ('previously_verified','formatting_only','value_correction','unresolved'):
        lines.extend(['## '+kind,''])
        for row in results:
            if row['kind']!=kind: continue
            pair=row['pair']
            lines.append('- '+row['raw_cell'])
            if pair: lines.append('  - '+pair['literal']+' → '+pair['confirmed_value']+
                                  ('; есть расхождение с ML' if row['entity_disagreement'] else '; ML выделяет те же сущности'))
        lines.append('')
    (output/'README.md').write_text('\n'.join(lines),encoding='utf-8')
    print(summary)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    for name in ('source','confirmation','output'): cli.add_argument('--'+name,type=Path,required=True)
    args=cli.parse_args()
    report(args.source,args.confirmation,args.output)

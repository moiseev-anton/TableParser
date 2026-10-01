"""Offline masked-label experiment with an ablation; never activates weights."""
import argparse
import copy
import warnings
from collections import Counter
from pathlib import Path

from extraction_ml import span_metrics
from extraction_partial_training import build_samples, fit_heads
from extraction_v2 import predict_joint
from file_utils import read_json, save_json, digest
from prepare_verified_pairs import close_text


def train(previous, prepared, output, background_manifest=None):
    import joblib
    from sklearn.exceptions import ConvergenceWarning
    from threadpoolctl import threadpool_limits
    if output.exists():
        raise ValueError('Output exists')
    metadata=read_json(previous/'summary.json')
    if background_manifest is None and set(metadata.get('preserved_heads',[])) & {'subject','teacher','classroom'}:
        raise ValueError('Inherited heads: specify their actual --background-manifest; latest manifest is not their training source')
    background_manifest=background_manifest or previous/'training_manifest.json'
    paths=[previous/n for n in ('model.joblib','training_manifest.json','predictions.json','summary.json')]
    paths += [background_manifest,prepared/'dataset.json',prepared/'summary.json',Path(__file__),
              Path('extraction_partial_training.py'),Path('extraction_ml.py'),Path('extraction_v2.py')]
    hashes={str(p.resolve()):digest(p) for p in paths}
    old=joblib.load(previous/'model.joblib')
    full=read_json(background_manifest)
    partial=read_json(prepared/'dataset.json')
    diagnostic=read_json(previous/'predictions.json')
    controls=read_json(previous/'summary.json')['excluded_control_raw']
    controls=list(set(controls+[r['raw_cell'] for r in diagnostic]))
    blocked={r['group_id'] for r in partial if r['split']=='development_only' or
             any(close_text(r['raw_cell'],raw) for raw in controls)}
    partial=[dict(r,split='development_only' if r['group_id'] in blocked else r['split']) for r in partial]
    print('Preparing masked samples',flush=True)
    samples,counts=build_samples(full,partial)
    # Both models see the same background; only verified token samples differ.
    background={field:{key:[value for value,origin in zip(values,sample['origins']) if origin['kind']=='full']
                       for key,values in sample.items()} for field,sample in samples.items()}
    models={}; convergence={}
    for name,data in [('background_only',background),('with_partial',samples)]:
        print('Training '+name,flush=True)
        with threadpool_limits(limits=1), warnings.catch_warnings(record=True) as captured:
            warnings.simplefilter('always',ConvergenceWarning)
            heads=fit_heads(data,old['vectorizer'])
        convergence[name]=[str(w.message) for w in captured if issubclass(w.category,ConvergenceWarning)]
        models[name]=dict(old,heads=dict(old['heads'],**heads))
    print('Evaluating fixed diagnostics',flush=True)
    for row in diagnostic:
        for name,model in [('production',old),*models.items()]:
            row[name+'_spans']=predict_joint(row['raw_cell'],model['vectorizer'],model['heads'])
    metrics={kind:{name:span_metrics([r for r in diagnostic if r['kind']==kind],name+'_spans')
                   for name in ('production',*models)} for kind in sorted({r['kind'] for r in diagnostic})}
    changes=[]
    for row in diagnostic:
        def signature(spans): return {(s['field'],s['start'],s['end']) for s in spans}
        if signature(row['production_spans'])!=signature(row['with_partial_spans']):
            truth=signature(row['expected_spans'])
            changes.append(dict(id=row['id'],raw_cell=row['raw_cell'],kind=row['kind'],
                before_correct=signature(row['production_spans'])==truth,
                after_correct=signature(row['with_partial_spans'])==truth,
                partial_differs_from_background=signature(row['background_only_spans'])!=signature(row['with_partial_spans'])))
    probes=[]
    for row in partial:
        expected=row['verified_span']
        matches={}
        for name,model in [('production',old),*models.items()]:
            predicted=predict_joint(row['raw_cell'],model['vectorizer'],model['heads'])
            matches[name]=any((s['field'],s['start'],s['end'])==
                (expected['field'],expected['start'],expected['end']) for s in predicted)
        probes.append(dict(id=row['id'],raw_cell=row['raw_cell'],split=row['split'],verified_span=expected,
                           span_present=matches,independent_evaluation=False))
    for path,expected in hashes.items():
        if digest(Path(path))!=expected: raise ValueError('Input changed: '+path)
    output.mkdir(parents=True,exist_ok=False)
    for name,model in models.items(): joblib.dump(model,output/(name+'.joblib'),compress=3)
    save_json(output/'predictions.json',diagnostic)
    save_json(output/'partial_manifest.json',partial)
    save_json(output/'partial_probes.json',probes)
    save_json(output/'changed_cases.json',changes)
    summary=dict(counts=counts,partial_splits=dict(Counter(r['split'] for r in partial)),
                 metrics=metrics,convergence_warnings=convergence,changed_diagnostic_cases=len(changes),
                 input_sha256=hashes,background_manifest=str(background_manifest.resolve()),
                 automatic_application=False,updated_heads=list(samples),
                 limitations=['Known development diagnostics, not a blind accuracy estimate.',
                     'Partial training probes are fit diagnostics, not validation.',
                     'Old background and frozen vocabulary inherit the previous experiment protocol.',
                     'Unverified tokens masked; identification targets never enter extraction features.',
                     'Production model and config unchanged.'])
    save_json(output/'summary.json',summary)
    print({kind:{name:m['exact_cells'] for name,m in values.items()} for kind,values in metrics.items()},flush=True)
    print('Changed diagnostic cases:',len(changes),'Convergence:',convergence,flush=True)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    for name in ('previous','prepared','output'): cli.add_argument('--'+name,type=Path,required=True)
    cli.add_argument('--background-manifest',type=Path)
    args=cli.parse_args()
    train(args.previous,args.prepared,args.output,args.background_manifest)

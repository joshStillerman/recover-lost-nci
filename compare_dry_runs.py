#!/usr/bin/env python3
"""Compare two saved NCI dry-run directories without archive, SQL or model access."""
import argparse
import hashlib
import json
from pathlib import Path


def read(stage,name):
    return json.loads((stage/name).read_text())


def usage(review):
    if review.get('usage_summary'):
        return review['usage_summary']
    responses=review.get('raw_responses') or [review.get('raw_response',{})]
    result={}
    for field in ('total_duration','load_duration','prompt_eval_duration','eval_duration',
                  'prompt_eval_count','prompt_eval_cached_count','eval_count'):
        values=[row.get(field) for row in responses]
        result[field]=sum(values) if all(isinstance(v,(int,float)) for v in values) else None
    return result


def show(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True)


def metrics(old,new,old_wall,new_wall):
    before,after=usage(old),usage(new)
    print('\nMODEL USAGE AND TIMING (seconds)')
    print(f'{"Metric":30} {"Previous":>14} {"New":>14} {"Change":>12}')
    def row(label,a,b,integer=False):
        def fmt(value):
            if value is None:return 'not reported'
            return str(int(value)) if integer else f'{value:.3f}'
        change=f'{100*(b/a-1):+.1f}%' if a is not None and b is not None and a else ''
        print(f'{label:30} {fmt(a):>14} {fmt(b):>14} {change:>12}')
    row('Wall time (supplied)',old_wall,new_wall)
    if old_wall and new_wall:
        print(f'  End-to-end speedup: {old_wall/new_wall:.2f}x')
    for label,key in [('Model total','total_duration'),('Model loading','load_duration'),
                      ('Prompt evaluation','prompt_eval_duration'),('Output generation','eval_duration')]:
        a,b=before.get(key),after.get(key)
        row(label,None if a is None else a/1e9,None if b is None else b/1e9)
    for label,key in [('Prompt tokens','prompt_eval_count'),('Cached prompt tokens','prompt_eval_cached_count'),
                      ('Output tokens','eval_count')]:
        row(label,before.get(key),after.get(key),integer=True)
    for label,count,duration in [('Prompt tokens/s','prompt_eval_count','prompt_eval_duration'),
                                 ('Output tokens/s','eval_count','eval_duration')]:
        values=[]
        for data in (before,after):
            values.append(data[count]*1e9/data[duration]
                          if data.get(count) is not None and data.get(duration) else None)
        row(label,*values)
    def calls(review):
        if review.get('skipped'):return 0
        if review.get('prompt_stats',{}).get('model_calls') is not None:
            return review['prompt_stats']['model_calls']
        return len(review.get('raw_responses') or ([review['raw_response']] if review.get('raw_response') else []))
    row('Model calls',calls(old),calls(new),integer=True)
    print('Token/timing fields are Ollama-reported totals; wall time is supplied separately.')
    for label,review in [('Previous',old),('New',new)]:
        selection=review.get('prompt_selection',{})
        print(f'  {label} prompt stats:',show(review.get('prompt_stats',{})))
        if selection:
            print(f'  {label} source/rule selection:',show({k:selection.get(k) for k in
                ('source_entries','selected_entries','omitted_entries','matching_rules','model_rules','omitted_rules')}))
            print(f'  {label} omitted entries:',show(selection.get('omitted',[])))


def claims(label,review):
    rows=review.get('claims',[]);qualified=review.get('qualified',{})
    print(f'\n{label.upper()} LOGBOOK CLAIMS: {len(rows)} extracted; '
          f'{sum(bool(r.get("accepted")) for r in rows)} accepted claims; '
          f'{sum(bool(r.get("applied")) for r in qualified.values())} applied node assignments')
    if review.get('skipped'):print('  Model skipped:',review.get('reason'))
    for row in rows:
        claim=row.get('claim',row);decision=qualified.get(claim.get('path'),{})
        state='REJECTED' if not row.get('accepted') else 'APPLIED' if decision.get('applied') else 'ACCEPTED, NOT APPLIED'
        print(f'  {state}: {claim.get("path")} = {claim.get("value")} {claim.get("units")}')
        print('    Citation:',show(dict(dbkey=claim.get('dbkey'),guid=row.get('guid') or decision.get('guid'),
              entered=row.get('entered') or decision.get('entered'),applies_to_shot=claim.get('applies_to_shot'),
              nature=claim.get('nature'))))
        print('    Exact quote:',show(claim.get('quote')))
        if row.get('reason'):print('    Rejection reason:',row['reason'])
        if decision.get('reason'):print('    Application reason:',decision['reason'])
        if row.get('accepted'):
            print('    Converted value:',show(dict(value=row.get('value'),unit=row.get('storage_unit'),
                  dtype=row.get('dtype'),meaningful_value_hex=row.get('meaningful_value_hex'))))


def digest(path):
    result=hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda:source.read(1024*1024),b''):result.update(block)
    return result.hexdigest()


def candidate(stage,extension):
    found=list(stage.glob('*.'+extension))
    if len(found)!=1:raise ValueError(f'Expected one .{extension} file in {stage}, found {len(found)}')
    return found[0]


def compare(args):
    old_stage=Path(args.previous);new_stage=Path(args.new)
    old=read(old_stage,'report.json');new=read(new_stage,'report.json')
    if (old['tree'],old['shot'])!=(new['tree'],new['shot']):
        raise ValueError('The reports describe different tree/shot pairs')
    reviews=[read(stage,'logbook-model-review.json') for stage in (old_stage,new_stage)]
    print(f'Comparing {old["tree"]} {old["shot"]}')
    print('Previous:',old_stage);print('New:     ',new_stage)
    for label,report,review in zip(('Previous','New'),(old,new),reviews):
        print(f'{label} status: {report.get("status")}; model: {review.get("returned_model",review.get("model"))}; '
              f'endpoint: {review.get("endpoint")}')
        print(f'{label} policies: {review.get("policy")}; {review.get("prompt_policy","original prompt")}')
        print(f'{label} native validation:',show(report.get('native_validation')))
        print(f'{label} source hashes verified unchanged:',report.get('source_hashes_verified_unchanged'))
    metrics(*reviews,args.old_wall,args.new_wall)
    for label,review in zip(('Previous','New'),reviews):claims(label,review)

    print('\nRECOVERY COUNTS')
    for key in sorted(set(old.get('counts',{}))|set(new.get('counts',{}))):
        a=old.get('counts',{}).get(key);b=new.get('counts',{}).get(key)
        print(f'  {key}: {a} -> {b}'+('  CHANGED' if a!=b else ''))
    for key in ('primary_donor','donors_before','donors_after','trend_context_donors'):
        a,b=old.get(key),new.get(key)
        print(f'  {key}: {show(a)} -> {show(b)}'+('  CHANGED' if a!=b else ''))

    before={row['path']:row for row in old.get('inline_decisions',[])}
    after={row['path']:row for row in new.get('inline_decisions',[])}
    changed=[];methods=[]
    for path in sorted(set(before)|set(after)):
        a,b=before.get(path),after.get(path)
        if a is None or b is None or show(a.get('final_value'))!=show(b.get('final_value')):
            changed.append(path)
        elif (a.get('final_status',a.get('status')),a.get('donor'))!=(b.get('final_status',b.get('status')),b.get('donor')):
            methods.append(path)
    print(f'\nPROPOSED INLINE VALUE CHANGES: {len(changed)}')
    for path in changed:
        print(' ',path)
        for label,mapping in [('Previous',before),('New',after)]:
            decision=mapping.get(path)
            print(f'    {label}:',show(decision.get('final_value')) if decision else 'decision absent')
            if decision:print('      Method:',decision.get('final_status',decision.get('status')),'donor:',decision.get('donor'))
    print(f'\nMETHOD/DONOR CHANGES WITH IDENTICAL INLINE VALUES: {len(methods)}')
    for path in methods:
        print(' ',path)
        for label,mapping in [('Previous',before),('New',after)]:
            decision=mapping[path]
            print(f'    {label}:',decision.get('final_status',decision.get('status')),'donor:',decision.get('donor'))

    print('\nTRIPLET SHA256 COMPARISON')
    for extension in ('tree','datafile','characteristics'):
        a=candidate(old_stage,extension);b=candidate(new_stage,extension)
        da,db=digest(a),digest(b)
        print(f'  .{extension}: '+('IDENTICAL' if da==db else 'DIFFERENT'))
        print('    Previous:',da);print('    New:     ',db)
    a=candidate(old_stage,'characteristics').read_bytes();b=candidate(new_stage,'characteristics').read_bytes()
    if len(a)!=len(b) or len(a)%42:
        print('NCI sizes differ or are not multiples of 42; per-node binary comparison unavailable.')
    else:
        manifest=read(new_stage,'manifest.json');paths={n['node']:n['path'] for n in manifest['nodes']}
        nodes=[n for n in range(len(a)//42) if a[n*42:(n+1)*42]!=b[n*42:(n+1)*42]]
        print(f'\nCHANGED 42-BYTE NCI ENTRIES: {len(nodes)}')
        for node in nodes:
            print(f'  NID {node}: {paths.get(node,"unlinked node")}')
            print('    Previous:',a[node*42:(node+1)*42].hex())
            print('    New:     ',b[node*42:(node+1)*42].hex())
    print('\nDRAFT LOGBOOK ENTRIES')
    print('  Previous:',old_stage/'logbook-entry.txt')
    print('  New:     ',new_stage/'logbook-entry.txt')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('previous',help='previous dry-run triplet directory')
    parser.add_argument('new',help='new dry-run triplet directory')
    parser.add_argument('--old-wall',type=float,help='previous wall time in seconds, from shell time')
    parser.add_argument('--new-wall',type=float,help='new wall time in seconds, from shell time')
    args=parser.parse_args()
    try:compare(args)
    except (OSError,ValueError,KeyError) as exc:parser.exit(1,str(exc)+'\n')


if __name__=='__main__':main()

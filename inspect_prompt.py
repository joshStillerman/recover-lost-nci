#!/usr/bin/env python3
"""Read the compact prompt audit and timings from a completed dry run."""
import argparse
import json
import os
from pathlib import Path


def read(path):return json.loads(Path(path).read_text())


def latest(tree,shot):
    found=[]
    for work in Path('/tmp').glob('nci-repair-work-*'):
        try:
            if work.stat().st_uid!=os.getuid():continue
            result=read(work/'result.json')
            if not result.get('dry_run'):continue
            stage=Path(result['triplet_directory']);report=read(stage/'report.json')
            review=read(stage/'logbook-model-review.json')
            if report['tree']==tree and report['shot']==shot and review.get('prompt_policy')=='compact-cited-shot-context-v2':
                found.append(((work/'result.json').stat().st_mtime,stage))
        except (OSError,ValueError,KeyError):continue
    if not found:raise ValueError('No completed compact-prompt dry run found for that tree/shot')
    return max(found,key=lambda item:item[0])[1]


def inspect(stage):
    stage=Path(stage)
    report=read(stage/'report.json');review=read(stage/'logbook-model-review.json')
    selection=review.get('prompt_selection',{});stats=review.get('prompt_stats',{})
    usage=review.get('usage_summary') or review.get('raw_response',{})
    print('Results:',stage)
    print('Status:',report['status'])
    print('Policy:',review.get('policy'))
    print('Prompt policy:',review.get('prompt_policy','not reported'))
    print('Model:',review.get('returned_model',review.get('model')))
    print('Endpoint:',review.get('endpoint'))
    print('\nPrompt size/calls:')
    print(json.dumps(stats,indent=2))
    print('\nSource selection:')
    for field in ('source_entries','selected_entries','omitted_entries','matching_rules','model_rules','omitted_rules'):
        print(f'  {field}: {selection.get(field,"not reported")}')
    print('  Selected DBKEYs:',[entry['dbkey'] for entry in selection.get('selected',[])])
    for entry in selection.get('omitted',[]):print(f"  Omitted {entry['dbkey']}: {entry['reason']}")
    print('\nModel timings:')
    for field in ('total_duration','load_duration','prompt_eval_duration','eval_duration'):
        number=usage.get(field)
        print(' ',field+':',f'{number/1e9:.3f} s' if number is not None else 'not reported')
    for field in ('prompt_eval_count','prompt_eval_cached_count','eval_count'):
        print(' ',field+':',usage.get(field,'not reported'))
    claims=review.get('claims',[]);qualified=review.get('qualified',{})
    print('\nExtracted claims:',len(claims))
    print('Applied node assignments:',sum(bool(row.get('applied')) for row in qualified.values()))
    for row in claims:
        claim=row['claim'];decision=qualified.get(claim.get('path'),{})
        state='REJECTED' if not row.get('accepted') else 'APPLIED' if decision.get('applied') else 'QUALIFIED, NOT APPLIED'
        print(f"  {state}: {claim.get('path')}; entry {claim.get('dbkey')}; {claim.get('value')} {claim.get('units')}")
        print('    Quote:',claim.get('quote'))
        if row.get('reason') or decision.get('reason'):print('    Reason:',row.get('reason') or decision.get('reason'))
    print('\nRecovery counts:',report.get('counts'))
    print('Native validation:',report.get('native_validation'))
    print('Source hashes unchanged:',report.get('source_hashes_verified_unchanged'))
    print('\nExact prompt input, excerpt offsets and source selection:',stage/'logbook-model-review.json')
    print('Complete original entries and citations:',stage/'logbook-context.json')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage',nargs='?',help='printed dry-run triplet directory')
    parser.add_argument('--latest',action='store_true',help='latest completed compact-prompt dry run owned by this user')
    parser.add_argument('--tree',default='spectroscopy')
    parser.add_argument('--shot',type=int,default=1000616005)
    args=parser.parse_args()
    if bool(args.stage)==args.latest:parser.error('supply a stage directory or --latest')
    try:inspect(latest(args.tree,args.shot) if args.latest else Path(args.stage))
    except (OSError,ValueError,KeyError) as exc:parser.exit(1,str(exc)+'\n')


if __name__=='__main__':main()

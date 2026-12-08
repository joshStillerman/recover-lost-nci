#!/usr/bin/env python3
"""Build staged MDSplus NCI proposals, caveats and logbook drafts for a shot list.

Never installs characteristics in the source archive. A separate prepare command
creates an explicitly acknowledged, temporary tree-path overlay for a user's shell.
"""
from __future__ import annotations
import argparse
import csv
from collections import Counter, defaultdict
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import struct
import subprocess
import sys

from nci_recover import (FormatError, scan, reconstruct, parse_descriptor, chain_payload,
                         tree_nodes, decode_nci, digest, rfa_to_offset, write_json)
from fill_inline_consensus import inline_value
from recovery_rules import chromex_inferences
from progression import propose_progression, POLICY as PROGRESSION_POLICY
from logbook_support import shot_context, path_evidence, POLICY as LOGBOOK_POLICY
from logbook_model import extract as extract_logbook, POLICY as CLAIMS_POLICY
from insertion_timing import (acquisition_references, inline_timing,
                              POLICY as TIMING_POLICY, WITHHELD)

TERMINAL = {'proposed', 'partial', 'reference_test', 'skipped_intact'}
DONOR_POLICY = 'filename-bracketing-closer-before-ties-v3'


def now():
    return datetime.now(timezone.utc).isoformat()


def file_hash(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024*1024), b''):
            h.update(block)
    return h.hexdigest()


def read_shots(path):
    result = []
    for line in Path(path).read_text().splitlines():
        for value in re.split(r'[\s,]+', line.split('#',1)[0].strip()):
            if not value:
                continue
            if not value.isdigit() or not 0 < int(value) < 2**31:
                raise ValueError(f'invalid positive shot number: {value!r}')
            if int(value) not in result:
                result.append(int(value))
    if not result:
        raise ValueError('shot list is empty')
    return result


def inventory(source, tree):
    pattern = re.compile(re.escape(tree)+r'_(\d+)\.(tree|datafile|characteristics)$', re.I)
    groups = defaultdict(dict)
    for directory, _, files in os.walk(source):
        for name in files:
            match = pattern.fullmatch(name)
            if match:
                key = (int(match[1]), str(Path(directory).resolve()), name.rsplit('.',1)[0].lower())
                ext = match[2].lower()
                if ext in groups[key]:
                    raise FormatError(f'duplicate case-variant file: {directory}/{name}')
                groups[key][ext] = str((Path(directory)/name).resolve())
    indexed = defaultdict(list)
    for (shot,_,_), files in groups.items():
        indexed[shot].append(files)
    return indexed


def database(path):
    db = sqlite3.connect(path)
    db.execute('PRAGMA journal_mode=WAL')
    db.executescript('''
    CREATE TABLE IF NOT EXISTS repairs (
      repair_id TEXT PRIMARY KEY, tree TEXT NOT NULL, shot INTEGER NOT NULL,
      revision INTEGER NOT NULL, status TEXT NOT NULL, created_utc TEXT NOT NULL,
      stage TEXT NOT NULL, report_json TEXT NOT NULL, logbook_text TEXT NOT NULL,
      UNIQUE(tree,shot,revision));
    CREATE TABLE IF NOT EXISTS sessions (
      session_id TEXT PRIMARY KEY, repair_id TEXT NOT NULL, created_utc TEXT NOT NULL,
      closed_utc TEXT, username TEXT, overlay TEXT NOT NULL);
    ''')
    return db


@lru_cache(maxsize=5)
def profile(shot, paths_json):
    files = json.loads(paths_json)
    tree, data, nci = [Path(files[ext]).read_bytes() for ext in ('tree','datafile','characteristics')]
    result = scan(tree, data, array_header_bytes=16)
    nodes = result['nodes']
    if len({n['path'] for n in nodes if n['linked']}) != sum(n['linked'] for n in nodes):
        raise FormatError('donor has duplicate linked paths')
    if len(nci) != len(nodes)*42:
        raise FormatError('donor characteristics size does not match its tree')
    by_head = {c['head_offset']:c for c in result['candidates']}
    records, models = {}, {16,24}
    external = 0
    for node in nodes:
        rec = nci[node['node']*42:(node['node']+1)*42]
        info = decode_nci(rec)
        if info['kind'] == 'inline':
            inline_value(rec,nodes)  # check size and any NID reference
        if info['kind'] != 'external':
            continue
        if info['flags2'] & (2|8|16):
            raise FormatError('unsupported donor error/headerless/extended NCI entry')
        c = by_head.get(rfa_to_offset(bytes.fromhex(info['rfa'])))
        if not c or not c['descriptor_valid'] or c['node'] != node['node']:
            raise FormatError(f'donor NCI pointer does not identify a valid record at node {node["node"]}')
        if (info['class'],info['dtype'],info['record_length']) != (c['class'],c['dtype'],c['record_length']):
            raise FormatError('donor descriptor and NCI disagree')
        payload = chain_payload(data,c['fragments'])
        possibilities = {16:c['logical_length_32'],24:parse_descriptor(payload,24)['logical_length_32']}
        models &= {model for model,length in possibilities.items() if length == info['length']}
        if node['linked']:
            records[node['path']] = payload
        external += 1
    if not models:
        raise FormatError('donor lengths fit neither supported 32-bit array model')
    return dict(shot=shot,nodes=nodes,nci=nci,records=records,models=sorted(models),external=external,
                by_path={n['path']:n for n in nodes if n['linked']},
                hashes={files['tree']:digest(tree),files['datafile']:digest(data),files['characteristics']:digest(nci)})


def nearest(shots, center):
    return sorted(shots,key=lambda s:(abs(s-center),s>center,s))


def donor_set(index, target, count, distance):
    filename_mode=hasattr(index,'candidate_shots')
    eligible=[]
    if not filename_mode:
        eligible = [s for s,entries in index.items() if s != target and len(entries)==1
                    and set(entries[0])=={'tree','datafile','characteristics'}]
        if distance is not None:
            eligible = [s for s in eligible if abs(s-target)<=distance]
    warnings = []
    sides = []
    # Search outward independently on each side. Extra earlier shots must not
    # displace a later shot, even if the later shot is farther away.
    for side in ('before','after'):
        shots=(index.candidate_shots(target,side,distance) if filename_mode else
               sorted((s for s in eligible if (s<target if side=='before' else s>target)),reverse=side=='before'))
        found=[]
        for shot in shots:
            if len(found)>=count:
                break
            try:
                found.append(profile(shot,json.dumps(index[shot][0],sort_keys=True)))
                if len(found)>=count:
                    break
            except (OSError,ValueError,struct.error) as exc:
                warnings.append(f'Donor {shot} rejected ({side} target): {exc}')
        if not found:
            warnings.append(f'No usable intact donor {side} target {target}; this restoration is not bracketed on that side.')
        sides.append(found)
    before,after=sides
    # Prefer the closer working shot across unequal gaps, and before on a tie.
    chosen=before+after
    chosen.sort(key=lambda donor:(abs(donor['shot']-target),donor['shot']>target,donor['shot']))
    return chosen,warnings


def put_inline(output,node,dtype,value):
    if len(value)>10:
        raise FormatError('inline value too large')
    rec = bytearray(42)
    struct.pack_into('<I',rec,0,0x4000 if dtype==192 else 0x2000 if dtype==193 else 0)
    rec[4],rec[18],rec[19],rec[29]=1,1,dtype,len(value)
    struct.pack_into('<I',rec,20,len(value)+8)
    rec[30:30+len(value)] = value
    output[node*42:(node+1)*42] = rec
    return digest(struct.pack('<HBBI',len(value),dtype,1,8)+value)


def qualify_inline(output,result,selections,donors,mode,target_shot,timing=None):
    decisions = []
    if not donors:
        return decisions
    target_map = {n['path']:n['node'] for n in result['nodes'] if n['linked']}
    primary = donors[0]
    timing = acquisition_references(donors) if timing is None else timing
    before=[d['shot'] for d in donors if d['shot']<target_shot]
    after=[d['shot'] for d in donors if d['shot']>target_shot]
    for node,row in zip(result['nodes'],selections):
        nid,path=node['node'],node['path']
        # Do not fill any node with external candidates, including unresolved ones.
        if not node['linked'] or row['candidate_count']:
            continue
        source = primary['by_path'].get(path)
        if not source or source['usage'] != node['usage']:
            continue
        rec=primary['nci'][source['node']*42:(source['node']+1)*42]
        value=inline_value(rec,primary['nodes'])
        if value is None:
            continue
        checks=[]
        for neighbour in donors[1:]:
            other=neighbour['by_path'].get(path)
            other_value=None
            if not other:
                outcome='path_missing'
            elif other['usage'] != node['usage']:
                outcome='usage_differs'
            else:
                raw=neighbour['nci'][other['node']*42:(other['node']+1)*42]
                other_value=inline_value(raw,neighbour['nodes'])
                outcome='agrees' if other_value==value else 'value_differs'
            checks.append(dict(shot=neighbour['shot'],node=other['node'] if other else None,outcome=outcome,
                               value=describe_inline(other_value)))
        consensus = bool(checks) and all(c['outcome']=='agrees' for c in checks)
        opposite=lambda shot:(shot>target_shot) != (primary['shot']>target_shot)
        conflict=bool(before and after and any(opposite(c['shot']) and c['outcome']=='value_differs' for c in checks))
        status='inferred_inline_consensus' if consensus else 'provisional_inline_donor'
        decision=dict(node=nid,path=path,status=status,donor=primary['shot'],donor_node=source['node'],
                      donor_value=describe_inline(value),questionable=not consensus,qualification=checks,
                      bracketed=bool(before and after),extra_suspicious=conflict,
                      severity='extra_suspicious' if conflict else 'questionable' if not consensus else 'consensus',
                      donor_choice='before' if primary['shot']<target_shot else 'after',
                      donor_distance=abs(primary['shot']-target_shot),
                      donor_choice_rule='closer usable shot; before on equal distance',
                      applied=consensus or mode=='proposed')
        if conflict:
            evidence=inline_timing(path,node['usage'],donors,timing)
            decision['insertion_timing']=evidence
            if any(item['postshot'] is True for item in evidence):
                reason='Before/after values differ and an intact donor wrote this small record after its digitizer acquisition-time proxy; likely computed after acquisition. Automatic filling is withheld.'
                decision.update(status=WITHHELD,final_status=WITHHELD,applied=False,
                                withheld_postshot=True,reason=reason)
                row.update(status=WITHHELD,withheld_postshot=True,rationale=reason,
                           insertion_timing=evidence)
                decisions.append(decision)
                continue
        if decision['applied']:
            dtype,_,raw=value
            if dtype==192:
                if raw not in target_map:
                    decision.update(applied=False,reason='NID target absent in repaired tree')
                    decisions.append(decision)
                    continue
                raw=struct.pack('<I',target_map[raw])
            sha=put_inline(output,nid,dtype,raw)
            row.update(status=status,inferred_serialized_sha256=sha,donor=primary['shot'],
                       qualification=checks,meaningful_value_hex=raw.hex(),
                       extra_suspicious=conflict,donor_choice=decision['donor_choice'])
        decisions.append(decision)
    return decisions


def describe_inline(value):
    if value is None:
        return None
    dtype,size,raw=value
    result=dict(dtype=dtype,bytes=size,value=raw.hex() if isinstance(raw,(bytes,bytearray)) else raw)
    formats={2:'B',3:'H',4:'I',5:'Q',6:'b',7:'h',8:'i',9:'q',52:'f',53:'d'}
    if dtype in formats and len(raw)==struct.calcsize(formats[dtype]):
        result['decoded']=struct.unpack('<'+formats[dtype],raw)[0]
    elif dtype==10 and size==4:
        import math
        first,last=struct.unpack('<HH',raw);exponent=(first>>7)&255
        if exponent:
            number=math.ldexp((1<<23)|((first&127)<<16)|last,exponent-152)
            result['decoded']=-number if first&32768 else number
    elif dtype in (14,191,193):
        result['decoded']=raw.decode(errors='replace')
    elif dtype==192:
        result['decoded']=raw
    return result


def apply_progressions(output,result,selections,decisions,donors,target,mode,logbook=None):
    reviews=[]
    for decision in decisions:
        failures=path_evidence(logbook or {},decision['path'])
        decision['logbook_acquisition_warnings']=failures
        if not decision['questionable']:
            continue
        nid=decision['node'];row=selections[nid]
        if decision.get('withheld_postshot'):
            reviews.append(dict(node=nid,path=decision['path'],policy=PROGRESSION_POLICY,
                                accepted=False,applied=False,reason=decision['reason'],
                                insertion_timing=decision['insertion_timing']))
            continue
        proposal,review=propose_progression(decision['path'],result['nodes'][nid]['usage'],target,donors)
        review['node']=nid
        review['applied']=False
        review['logbook_acquisition_warnings']=failures
        if row['status'].startswith('inferred_'):
            review.update(accepted=False,reason='Higher-priority target-data or cited logbook inference takes precedence.',
                          preferred_status=row['status'])
        elif failures:
            review.update(accepted=False,reason='Logbook reports an acquisition failure in this instrument; automatic interpolation withheld.')
        elif proposal and mode=='proposed':
            sha=put_inline(output,nid,proposal['dtype'],proposal['value'])
            status='inferred_interpolated_progression'
            row.update(status=status,inferred_serialized_sha256=sha,
                       meaningful_value_hex=proposal['value'].hex(),evidence=proposal['evidence'],
                       rationale='Corroborated local linear progression, interpolated between bracketing shots.')
            decision.update(final_status=status,applied=True,evidence=proposal['evidence'])
            review['applied']=True
        elif proposal:
            review['reason']='Qualified estimate retained for review; conservative mode leaves questionable values unresolved.'
        reviews.append(review)
    return reviews


def draft_logbook(report):
    counts=report.get('counts',{})
    text=[f"PROPOSED RESTORATION: {report['tree']} shot {report['shot']}",
          f"Repair ID: {report['repair_id']}",f"Result: {report['status']}",
          f"Created (UTC): {report['created_utc']}",
          'The source archive was not repaired in place. The candidate requires explicit opt-in.',
          '',f"Primary donor: {report.get('primary_donor')}",
          f"Before donors (nearest first): {report.get('donors_before',[])}",
          f"After donors (nearest first): {report.get('donors_after',[])}",
          f"Bracketing on both sides: {report.get('bracketed',False)}",
          'Donor choice: closest working shot; before on equal distance. Before/after conflicts are EXTRA SUSPICIOUS.',
          f"Filename lookup entrypoint: {report.get('lookup_entrypoint','directory inventory')}",
          f"Donor qualification shots: {report.get('qualification_donors',[])}",
          f"Logical array header accounting: {report.get('array_header_bytes','unknown')} bytes",
          f"External records selected: {counts.get('external_selected',0)}",
          f"Competing external revisions selected by latest placement: {counts.get('latest_hypotheses',0)}",
          f"Inline values with donor consensus: {counts.get('consensus_inline',0)}",
          f"Questionable donor inline values: {counts.get('questionable_inline',0)}",
          f"Extra suspicious before/after conflicts: {counts.get('extra_suspicious_inline',0)}",
          f"Questionable donor values left provisional: {counts.get('provisional_inline',0)}",
          f"WITHHELD — likely computed after acquisition: {counts.get('withheld_postshot_inline',0)}",
          f"Inline values inferred from surviving records: {counts.get('data_inferences',0)}",
          f"Inline values interpolated from a qualified local progression: {counts.get('interpolated_inline',0)}",
          f"Inline values inferred from explicit cited logbook observations: {counts.get('logbook_inferences',0)}",
          f"Progression context shots: {report.get('trend_context_donors',[])}",
          f"Nodes without a proposed value (empty versus missing remains unknown): {counts.get('unknown_or_empty',0)}",
          f"Native validation: {report.get('native_validation',{})}",'', 'Caveats:']
    text += ['- '+message for message in report.get('caveats',[])]
    cited=[d for d in report.get('inline_decisions',[]) if d.get('final_status')=='inferred_logbook_setting']
    if report.get('donor_acquisition_times'):
        text+=['','Acquisition-time proxies from intact donor digitizers:',
               'Earliest populated INPUT_n insertion time, excluding identical timestamps reused at the same path in different donor shots. This estimates acquisition; it is not the target shot time.']
        for reference in report['donor_acquisition_times']:
            anchor=reference.get('anchor')
            if anchor:
                text.append(f"- Donor {reference['shot']}: {anchor['path']} at {anchor['encoded_time']} (encoded MDSplus time; timezone unspecified); {reference['candidate_count']} usable channels, insertion span {reference['candidate_span_seconds']:.7f} s.")
            else:
                text.append(f"- Donor {reference['shot']}: unavailable ({reference['reason']}).")
    if cited:
        text+=['','Cited logbook replacements:']
        for decision in cited:
            evidence=decision['evidence']
            text.append(f"- {decision['path']}: {evidence['value']} {evidence['storage_unit']}; entry {evidence['dbkey']}: {evidence['quote']!r}; {evidence['caveat']}")
    if report.get('logbook_context'):
        context=report['logbook_context']
        text+=['','Supporting logbook context:',
               f"Snapshot: {report['logbook_snapshot']}; {len(context['entries'])} non-voided entries retained.",
               context['interpretation']]
        for failure in context['acquisition_failures']:
            text.append(f"- Entry {failure['dbkey']}, shot {failure['shot']}: {failure['device']} {failure['action']} reported failed. {failure['effect']}")
    withheld=[r for r in report.get('inline_decisions',[]) if r.get('withheld_postshot')]
    if withheld:
        text+=['','WITHHELD — likely computed after acquisition:',
               'These changing small records were left empty, not copied, interpolated, or filled by logbook inference.',
               'Insertion times below belong to the intact donor shots, not to the damaged target shot. Digitizer writes estimate acquisition time; this is a heuristic, not proof of computation.']
        for row in withheld:
            text.append(f"- {row['path']}: {row['reason']}")
            for item in row['insertion_timing']:
                anchor=item.get('acquisition_anchor')
                if anchor:
                    text.append(f"  Donor {item['donor']}: small record {item['encoded_time']}; acquisition proxy {anchor['path']} at {anchor['encoded_time']}; delta {item['seconds_after_acquisition_proxy']:+.7f} s. Dates are encoded MDSplus times, with no timezone assumed.")
                else:
                    text.append(f"  Donor {item['donor']}: timing unavailable ({item['reason']}).")
    questionable=[r for r in report.get('inline_decisions',[]) if r['questionable'] and not r.get('withheld_postshot')]
    if questionable:
        text+=['','Questionable small records (matched by full path):']
        for row in questionable:
            value=row.get('donor_value') or {}
            text.append(f"- {row['path']}: {'EXTRA SUSPICIOUS; '+row['donor_choice']+' chosen as donor; ' if row.get('extra_suspicious') else ''}{row.get('final_status',row['status'])}; primary value {value.get('decoded',value.get('value'))}; "+
                        ', '.join(f"{c['shot']} {c['outcome']} value={(c.get('value') or {}).get('decoded',(c.get('value') or {}).get('value'))}" for c in row['qualification']))
            if row.get('final_status')=='inferred_interpolated_progression':
                evidence=row['evidence']
                text.append(f"  INTERPOLATED value {evidence['encoded_value']}; local samples "+
                    ', '.join(f"{s['shot']}={s['value']}" for s in evidence['local_samples'])+
                    f"; excluded range samples {[(s['shot'],s['value']) for s in evidence['excluded_samples']]}; "+
                    evidence['caveat'])
            elif row.get('final_status')=='inferred_logbook_setting':
                evidence=row['evidence']
                text.append(f"  LOGBOOK value {evidence['value']} {evidence['storage_unit']}; entry {evidence['dbkey']}: {evidence['quote']!r}; {evidence['caveat']}")
    if report.get('error'):
        text+=['','Failure: '+report['error']]
    text += ['',f"Candidate directory: {report['stage']}",
             'This is a draft logbook entry. Publication to a logbook is a separate action.']
    return '\n'.join(text)+'\n'


def process_shot(args,index,shot,revision):
    stage=Path(args.out)/'shots'/str(shot)/f'r{revision:04d}'
    stage.mkdir(parents=True,exist_ok=False)
    report=dict(tree=args.tree,shot=shot,revision=revision,repair_id=f'{args.tree}-{shot}-r{revision}',
                created_utc=now(),stage=str(stage.resolve()),status='running',source_hashes={},caveats=[])
    try:
        if hasattr(index,'start_trace'):
            index.start_trace()
            report.update(lookup_entrypoint='TreeFileName',lookup_tree_path=index.path,
                          lookup_search_limit=args.max_shot_distance if args.max_shot_distance is not None else index.search_limit)
        entries=index.get(shot,[])
        if len(entries)!=1:
            raise FormatError('missing or ambiguous source shot paths')
        files=entries[0]
        report['source_files']=dict(files)
        if 'tree' not in files or 'datafile' not in files:
            raise FormatError('both a tree and a datafile are required')
        if 'characteristics' in files:
            report.update(status='skipped_intact',caveats=['An existing characteristics file was preserved; reconstruction was refused.'])
            return report
        report['source_hashes']={p:file_hash(p) for p in files.values()}
        donors,notes=donor_set(index,shot,args.neighbours,args.max_shot_distance)
        report['caveats']+=notes
        report.update(primary_donor=donors[0]['shot'] if donors else None,
                      qualification_donors=[d['shot'] for d in donors[1:]],
                      donors_before=[d['shot'] for d in donors if d['shot']<shot],
                      donors_after=[d['shot'] for d in donors if d['shot']>shot],
                      donor_policy=DONOR_POLICY,
                      bracketed=any(d['shot']<shot for d in donors) and any(d['shot']>shot for d in donors))
        for d in donors:
            report['source_hashes'].update(d['hashes'])
        trend_donors=[]
        if args.interpolation=='obvious':
            trend_donors,notes=donor_set(index,shot,max(args.neighbours,args.trend_neighbours),args.max_shot_distance)
            report['caveats']=list(dict.fromkeys(report['caveats']+notes))
            for d in trend_donors:
                report['source_hashes'].update(d['hashes'])
        report.update(interpolation_policy=PROGRESSION_POLICY if trend_donors else 'off',
                      trend_context_donors=[d['shot'] for d in trend_donors])
        if args.logbook_snapshot:
            snapshot=str(Path(args.logbook_snapshot).resolve())
            report['source_hashes'][snapshot]=file_hash(snapshot)
            report.update(logbook_snapshot=snapshot,
                          logbook_context=shot_context(snapshot,args.tree,shot,[d['shot'] for d in donors+trend_donors]))
            write_json(stage/'logbook-context.json',report['logbook_context'])
            report['caveats'].append('Logbook context is attached with entry IDs. Explicit DAQ failures withhold automatic interpolation for affected instruments. Other free text has not been automatically interpreted as setpoints.')
        if args.array_header_bytes=='auto':
            models=set.intersection(*(set(d['models']) for d in donors)) if donors else set()
            if not models:
                raise FormatError('no consistent donor-calibrated NCI length model; supply --array-header-bytes 16 or 24 after review')
            model=24 if 24 in models else 16
            if len(models)>1:
                report['caveats'].append('Donors do not distinguish the logical array models; selected 24 explicitly as a hypothesis.')
        else:
            model=int(args.array_header_bytes)
            report['caveats'].append(f'Logical array model {model} was explicitly specified, rather than automatically established.')
        report['array_header_bytes']=model
        tree,data=Path(files['tree']).read_bytes(),Path(files['datafile']).read_bytes()
        if digest(tree)!=report['source_hashes'][files['tree']] or digest(data)!=report['source_hashes'][files['datafile']]:
            raise FormatError('source changed while being read')
        result=scan(tree,data,array_header_bytes=model)
        if len({n['path'] for n in result['nodes'] if n['linked']}) != sum(n['linked'] for n in result['nodes']):
            raise FormatError('target tree has duplicate linked paths')
        raw,selections=reconstruct(result,'latest' if args.mode=='proposed' else 'unique')
        output=bytearray(raw)
        timing=acquisition_references(list({d['shot']:d for d in donors+trend_donors}.values()))
        report.update(insertion_timing_policy=TIMING_POLICY,donor_acquisition_times=list(timing.values()))
        decisions=qualify_inline(output,result,selections,donors,args.mode,shot,timing)
        selected={r['selected_head'] for r in selections if r['selected_head'] is not None}
        records={c['path']:chain_payload(data,c['fragments']) for c in result['candidates'] if c['head_offset'] in selected}
        inferences=chromex_inferences(records,donors) if args.tree=='spectroscopy' else {}
        by_path={n['path']:n for n in result['nodes'] if n['linked']}
        for path,inference in inferences.items():
            node=by_path.get(path)
            if not node or selections[node['node']]['candidate_count'] or selections[node['node']].get('withheld_postshot'):
                continue
            nid=node['node'];row=selections[nid]
            sha=put_inline(output,nid,inference['dtype'],inference['value'])
            row.update(status=inference['status'],inferred_serialized_sha256=sha,
                       meaningful_value_hex=inference['value'].hex(),rationale=inference['rationale'],evidence=inference['evidence'])
            for decision in decisions:
                if decision['node']==nid:
                    decision.update(final_status=inference['status'],applied=True,evidence=inference['evidence'])
        if args.logbook_model:
            if not report.get('logbook_context') or not args.node_rules:
                raise ValueError('LLM review requires a logbook snapshot and explicit --node-rules')
            rules_path=str(Path(args.node_rules).resolve())
            report['source_hashes'][rules_path]=file_hash(rules_path)
            rules=json.loads(Path(rules_path).read_text())
            accepted,review=extract_logbook(report['logbook_context'],rules,shot,decisions,args.logbook_model,args.logbook_endpoint)
            for path,claim in accepted.items():
                nid=by_path[path]['node'];row=selections[nid]
                if row.get('withheld_postshot'):
                    claim.update(applied=False,reason='Withheld likely post-shot computed value; logbook inference cannot override the insertion-time safeguard.')
                    continue
                if row['status'].startswith('inferred_') and row['status']!='inferred_inline_consensus':
                    claim.update(applied=False,reason='Surviving target-data inference takes precedence; inspect any disagreement.')
                    if row.get('meaningful_value_hex')!=claim['meaningful_value_hex']:
                        report['caveats'].append(f"Logbook entry {claim['dbkey']} conflicts with surviving target-data inference for {path}; target-data value retained and the conflict requires review.")
                    continue
                sha=put_inline(output,nid,claim['dtype'],bytes.fromhex(claim['meaningful_value_hex']))
                row.update(status='inferred_logbook_setting',inferred_serialized_sha256=sha,
                           meaningful_value_hex=claim['meaningful_value_hex'],evidence=claim)
                claim['applied']=True
                for decision in decisions:
                    if decision['node']==nid:
                        decision.update(final_status='inferred_logbook_setting',applied=True,evidence=claim)
            report['logbook_model_review']=dict(review,qualified=accepted)
            write_json(stage/'logbook-model-review.json',report['logbook_model_review'])
            report['caveats'].append('Local LLM logbook claims were checked against exact quotes, target-shot scope, configured node/units/ranges and conflicting claims. Accepted values remain inferred, not recovered historical bits.')
        report['progression_review']=apply_progressions(output,result,selections,decisions,trend_donors,shot,args.mode,report.get('logbook_context')) if trend_donors else []
        write_json(stage/'progression-review.json',report['progression_review'])
        if args.mode=='proposed' and donors:
            excluded=0x8|0x10|0x20|0x100|0x2000|0x4000
            for node in result['nodes']:
                primary=donors[0]['by_path'].get(node['path'])
                if not primary or primary['usage']!=node['usage']:
                    continue
                policy=struct.unpack_from('<I',donors[0]['nci'],primary['node']*42)[0]&~excluded
                refs=struct.unpack_from('<I',output,node['node']*42)[0]&(0x2000|0x4000)
                struct.pack_into('<I',output,node['node']*42,policy|refs)
            report['caveats'].append('State/setup/write/compression policy flags are inferred from the primary donor by path; insertion dates, ownership and status remain zero/unknown.')
        else:
            report['caveats'].append('State/policy flags are defaults, not recovered historical values; insertion dates, ownership and status remain unknown.')
        stem=Path(files['tree']).stem
        for ext,content in [('tree',tree),('datafile',data),('characteristics',output)]:
            (stage/(stem+'.'+ext)).write_bytes(content)
        statuses=Counter(r['status'] for r in selections)
        report['counts']=dict(external_selected=sum(r['selected_head'] is not None for r in selections),
            latest_hypotheses=statuses['latest_hypothesis'],consensus_inline=statuses['inferred_inline_consensus'],
            questionable_inline=sum(d['questionable'] for d in decisions),provisional_inline=statuses['provisional_inline_donor'],
            withheld_postshot_inline=statuses[WITHHELD],
            extra_suspicious_inline=sum(d['extra_suspicious'] for d in decisions),
            data_inferences=sum(v for k,v in statuses.items() if k.startswith('inferred_') and k not in ('inferred_inline_consensus','inferred_interpolated_progression','inferred_logbook_setting')),
            interpolated_inline=statuses['inferred_interpolated_progression'],
            logbook_inferences=statuses['inferred_logbook_setting'],
            unknown_or_empty=sum(decode_nci(output[n*42:(n+1)*42])['kind']=='empty' for n in range(len(result['nodes']))),
            invalid_descriptors=sum(not c['descriptor_valid'] for c in result['candidates']))
        report['inline_decisions']=decisions
        for decision in decisions:
            nid=decision['node']
            semantic=inline_value(output[nid*42:(nid+1)*42],result['nodes'])
            decision['final_value']=describe_inline(semantic)
        with (stage/'inline-review.csv').open('w',newline='') as stream:
            fields=['node','path','severity','donor','donor_choice','donor_distance','final_status','final_value','qualification','insertion_timing']
            writer=csv.DictWriter(stream,fields)
            writer.writeheader()
            for decision in decisions:
                if decision['questionable']:
                    row={key:decision.get(key) for key in fields}
                    row['final_status']=decision.get('final_status',decision['status'])
                    for key in ('final_value','qualification','insertion_timing'):
                        row[key]=json.dumps(row[key])
                    writer.writerow(row)
        report['caveats'] += ['A unique surviving external record may have been superseded by an inline put or clear.',
            'Agreement in adjacent donor shots supports an inline value but does not prove it for this shot.',
            'An empty candidate entry does not establish that the original node was empty.']
        if report['counts']['latest_hypotheses']:
            report['caveats'].append(f"{report['counts']['latest_hypotheses']} nodes use the last surviving physical record; placement is not a recovered insertion timestamp.")
        if report['counts']['questionable_inline']:
            report['caveats'].append(f"{report['counts']['questionable_inline']} donor inline values lacked unanimous adjacent-shot agreement. Per-node decisions distinguish data inference, provisional copying and omission.")
        if report['counts']['extra_suspicious_inline']:
            report['caveats'].append(f"{report['counts']['extra_suspicious_inline']} inline values differ before versus after the target and are EXTRA SUSPICIOUS. Likely post-shot computed values are withheld; other fallback values use the closer working shot, choosing before on ties. Independent target-data inferences retain separate provenance except for withheld computed values.")
        if report['counts']['withheld_postshot_inline']:
            report['caveats'].append(f"{report['counts']['withheld_postshot_inline']} changing inline values were left empty as likely computed after acquisition, using each intact donor's INPUT_n insertion-time proxy. Neither donor copying, interpolation, target-data inference nor logbook inference may fill these entries. The target's original insertion times remain unknown.")
        if report['counts']['interpolated_inline']:
            report['caveats'].append(f"{report['counts']['interpolated_inline']} inline values are interpolated in shot-number space using a corroborated local progression. These are estimates, not recovered measurements or original bits. Sharp regime breaks and excluded observations are retained in progression-review.json.")
        if not donors:
            report['caveats'].append('No intact donor was available; inline values could not be restored.')
        write_json(stage/'manifest.json',dict(format_version=2,repair_id=report['repair_id'],policy=args.mode,
            donor_policy=DONOR_POLICY,donors_before=report['donors_before'],donors_after=report['donors_after'],bracketed=report['bracketed'],
            interpolation_policy=report['interpolation_policy'],trend_context_donors=report['trend_context_donors'],progression_review=report['progression_review'],
            logbook_context=report.get('logbook_context'),
            logbook_model_review=report.get('logbook_model_review'),
            insertion_timing_policy=TIMING_POLICY,donor_acquisition_times=report['donor_acquisition_times'],
            source_hashes=report['source_hashes'],logical_length_convention=f'32-bit descriptors, {model}-byte array accounting',
            **result,selections=selections,summary=report['counts'],inline_qualification=decisions))
        if args.validation=='required':
            command=[sys.executable,str(Path(__file__).with_name('native_validate.py')),'--stage',str(stage)]
            if args.lib:
                command+=['--lib',args.lib]
            validation=subprocess.run(command,capture_output=True,text=True,timeout=args.validation_timeout)
            (stage/'native-validation.log').write_text(validation.stdout+validation.stderr)
            if validation.returncode:
                raise RuntimeError(f'native validation failed (exit {validation.returncode}); see native-validation.log')
            report['native_validation']=json.loads((stage/'native-validation.json').read_text())['summary']
        else:
            report['native_validation']={'status':'not_run'}
            report['caveats'].append('Native MDSplus retrieval/decompression validation was explicitly disabled.')
        report['status']='proposed' if args.mode=='proposed' else 'partial'
        if result['candidates'] and report['counts']['invalid_descriptors']:
            report['status']='needs_review'
        if 'characteristics' in files:
            from nci_recover import run_score
            run_score(argparse.Namespace(stage=stage,truth=files['characteristics']))
            report['held_out_comparison']=json.loads((stage/'comparison.json').read_text())
            if report['held_out_comparison']['differences']:
                report['status']='reference_mismatch'
            else:
                report['status']='reference_test'
        report['nci_sha256']=digest(output)
    except Exception as exc:
        report.update(status='failed',error=f'{type(exc).__name__}: {exc}')
    finally:
        if hasattr(index,'trace'):
            report['filename_lookups']=list(index.trace)
        changed=[]
        for path,expected in report['source_hashes'].items():
            try:
                if file_hash(path)!=expected:
                    changed.append(path)
            except OSError:
                changed.append(path)
        report['source_hashes_verified_unchanged']=not changed
        if changed:
            report.update(status='failed',error='Source hashes changed: '+repr(changed))
        report['logbook_text']=draft_logbook(report)
        write_json(stage/'report.json',report)
        (stage/'logbook-entry.txt').write_text(report['logbook_text'])
    return report


def run_batch(args):
    if args.test_intact:
        raise ValueError('Intact-shot reconstruction is disabled; existing characteristics must be preserved')
    profile.cache_clear()
    args.out=str(Path(args.out).resolve());args.source=str(Path(args.source).resolve())
    source,out=Path(args.source),Path(args.out)
    if not source.is_dir():
        raise ValueError('source directory does not exist')
    if out==source or source in out.parents:
        raise ValueError('output must be outside the source archive')
    config={k:getattr(args,k) for k in ('source','tree','mode','neighbours','max_shot_distance','array_header_bytes','validation','lib','test_intact','lookup','tree_path','filename_search_limit','interpolation','trend_neighbours','logbook_snapshot','logbook_model','logbook_endpoint','node_rules')}
    config['donor_policy']=DONOR_POLICY
    config['interpolation_policy']=PROGRESSION_POLICY
    config['logbook_policy']=LOGBOOK_POLICY
    config['claims_policy']=CLAIMS_POLICY
    config['insertion_timing_policy']=TIMING_POLICY
    if out.exists():
        if not args.resume or not (out/'config.json').exists():
            raise ValueError('output exists; use --resume for a matching batch')
        if json.loads((out/'config.json').read_text())!=config:
            raise ValueError('resume configuration differs; choose a new output directory')
    else:
        out.mkdir(parents=True,mode=0o700);write_json(out/'config.json',config)
    shots=read_shots(args.shots)
    if args.lookup=='filename':
        from tree_filename_lookup import FilenameIndex
        index=FilenameIndex(args.tree,source,args.lib,args.tree_path,args.filename_search_limit)
    else:
        index=inventory(source,args.tree)
    db=database(out/'repairs.sqlite');summaries=[]
    try:
        for shot in shots:
            old=db.execute('SELECT revision,status,report_json FROM repairs WHERE tree=? AND shot=? ORDER BY revision DESC LIMIT 1',(args.tree,shot)).fetchone()
            if old and old[1] in TERMINAL:
                prior=json.loads(old[2]);hashes=prior.get('source_hashes',{})
                artifact=Path(prior['stage'])
                matches=all(Path(p).exists() and file_hash(p)==h for p,h in hashes.items())
                current_entries=index.get(shot,[])
                matches=matches and len(current_entries)==1 and current_entries[0]==prior.get('source_files')
                if prior.get('nci_sha256'):
                    current,_=donor_set(index,shot,args.neighbours,args.max_shot_distance)
                    prior_donors=([prior['primary_donor']] if prior.get('primary_donor') is not None else [])+prior.get('qualification_donors',[])
                    matches=matches and [d['shot'] for d in current]==prior_donors
                    matches=matches and all(hashes.get(path)==value for donor in current for path,value in donor['hashes'].items())
                    trend,_=donor_set(index,shot,max(args.neighbours,args.trend_neighbours),args.max_shot_distance) if args.interpolation=='obvious' else ([],[])
                    matches=matches and [d['shot'] for d in trend]==prior.get('trend_context_donors',[])
                    matches=matches and all(hashes.get(path)==value for donor in trend for path,value in donor['hashes'].items())
                if prior.get('nci_sha256'):
                    nci=list(artifact.glob('*.characteristics'))
                    matches=matches and len(nci)==1 and file_hash(nci[0])==prior['nci_sha256']
                if matches and (artifact/'report.json').exists():
                    summaries.append(prior);print(f'{shot}: resumed, retained {old[1]}',flush=True);continue
            revision=old[0]+1 if old else 1
            while (out/'shots'/str(shot)/f'r{revision:04d}').exists():
                revision+=1
            print(f'{shot}: reconstructing revision {revision}',flush=True)
            report=process_shot(args,index,shot,revision)
            db.execute('INSERT INTO repairs VALUES (?,?,?,?,?,?,?,?,?)',
                (report['repair_id'],args.tree,shot,revision,report['status'],report['created_utc'],report['stage'],json.dumps(report),report['logbook_text']))
            db.commit();summaries.append(report)
            write_json(out/'summary.json',summaries)
            print(f"{shot}: {report['status']} — {report.get('counts',{})}",flush=True)
    finally:
        db.close()
        if hasattr(index,'close'):
            index.close()
    write_json(out/'summary.json',summaries)
    failed=sum(r['status'] in ('failed','needs_review','reference_mismatch') for r in summaries)
    print(f'Batch finished: {len(summaries)} shots, {failed} require failure review. Registry: {out/"repairs.sqlite"}')
    return 1 if failed else 0


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source',required=True)
    p.add_argument('--tree',required=True,type=str.lower)
    p.add_argument('--shots',required=True,help='text file: shot numbers separated by whitespace/commas; # comments supported')
    p.add_argument('--out',required=True)
    p.add_argument('--mode',choices=('conservative','proposed'),default='conservative')
    p.add_argument('--neighbours',type=int,default=1,help='usable intact donors PER SIDE of the target (default: nearest before and nearest after)')
    p.add_argument('--interpolation',choices=('obvious','off'),default='obvious',help='qualify local floating-point progressions; apply estimates only in proposed mode')
    p.add_argument('--trend-neighbours',type=int,default=3,help='usable context shots per side for progression checks (default 3); separate from donor consensus')
    p.add_argument('--logbook-snapshot',help='read-only JSON export from logbook_evidence.py; preserve citations and qualify acquisition failures')
    p.add_argument('--logbook-model',help='optional local Ollama model; requires logbook snapshot and explicit node rules')
    p.add_argument('--logbook-endpoint',default='http://127.0.0.1:11434')
    p.add_argument('--node-rules',help='JSON mapping of known node paths to quantity aliases, units and physical ranges')
    p.add_argument('--lookup',choices=('filename','inventory'),default='filename',help='resolve adjacent shots with TreeFileName (default); inventory is an explicit offline fallback')
    p.add_argument('--tree-path',help='explicit MDSplus tree path/search list; otherwise use tree_path, default_tree_path, or source')
    p.add_argument('--filename-search-limit',type=int,default=1000,help='maximum outward probes per side when max-shot-distance is omitted')
    p.add_argument('--max-shot-distance',type=int,help='maximum numeric distance from target to an eligible donor')
    p.add_argument('--array-header-bytes',choices=('auto','16','24'),default='auto')
    p.add_argument('--validation',choices=('required','off'),default='required')
    p.add_argument('--validation-timeout',type=int,default=600)
    p.add_argument('--lib',help='MDSplus library directory')
    p.set_defaults(test_intact=False)
    p.add_argument('--resume',action='store_true')
    args=p.parse_args()
    if (not re.fullmatch('[a-z][a-z0-9_]*',args.tree) or not 1<=args.neighbours<=20 or not 1<=args.trend_neighbours<=20
        or args.filename_search_limit<1 or args.max_shot_distance is not None and args.max_shot_distance<1):
        p.error('tree must be a simple name, neighbour counts must be 1..20, and search/distance limits must be positive')
    try:
        raise SystemExit(run_batch(args))
    except (OSError,ValueError,RuntimeError) as exc:
        p.exit(2,str(exc)+'\n')


if __name__=='__main__':main()

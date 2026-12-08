"""Deterministic logbook context and acquisition-failure qualification.

Free text is evidence, never executable instructions. This module does not
interpret arbitrary setpoints; a language-model extraction needs a separate,
citation-checked review before it can supply a replacement setting.
"""
import json
from pathlib import Path
import re


POLICY='cited-context-and-daq-failures-v1'


def shot_context(filename,tree,target,donor_shots):
    snapshot=json.loads(Path(filename).read_text())
    if snapshot.get('format_version')!=1 or not isinstance(snapshot.get('rows'),list):
        raise ValueError('unsupported logbook snapshot')
    rows=snapshot['rows']
    scope=set(donor_shots)|{target}
    runs={r['run'] for r in rows if r.get('shot') in scope and r.get('run') is not None}
    entries=[r for r in rows if not r.get('voided') and
             (r.get('shot') in scope or r.get('shot') is None and r.get('run') in runs)]
    keys=[r['dbkey'] for r in entries]
    if len(set(keys))!=len(keys):
        raise ValueError('duplicate logbook DBKEY in snapshot')
    failures=[]
    prefix='\\TOP.'+tree.upper()
    for row in entries:
        if row['topic'].strip().upper()!='DAQ_ERRORS':
            continue
        for match in re.finditer(r'\\[A-Z0-9_]+::TOP(?:[.:][A-Z0-9_$]+)+',row.get('text') or '',re.I):
            full=match.group().upper()
            local='\\TOP'+full.split('::TOP',1)[1]
            if not local.startswith(prefix+'.') and not local.startswith(prefix+':'):
                continue
            local='\\TOP'+local[len(prefix):]
            device,action=local.rsplit(':',1)
            failures.append(dict(dbkey=row['dbkey'],guid=row.get('guid'),shot=row.get('shot'),
                                 device=device,action=action,reported_path=full,
                                 effect='Acquisition action was reported as failed; inline readback validity is uncertain.'))
    return dict(policy=POLICY,source=snapshot.get('source'),fetched_utc=snapshot.get('fetched_utc'),
                context_shots=sorted(scope),entries=entries,acquisition_failures=failures,
                excluded_voided_entries=sum(bool(r.get('voided')) for r in rows),
                interpretation='Only explicit DAQ action paths are interpreted automatically. Other text is retained for review; silence does not confirm a setting or trend.')


def path_evidence(context,path):
    return [row for row in context.get('acquisition_failures',[]) if
            path==row['device'] or path.startswith(row['device']+':') or path.startswith(row['device']+'.')]

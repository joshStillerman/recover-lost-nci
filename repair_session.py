#!/usr/bin/env python3
"""Prepare an acknowledged temporary repaired view; never launches user code.

After prepare, SOURCE activate.sh in your existing shell and rerun your own
program. Source deactivate.sh when finished. The archive remains unchanged.
"""
import argparse
from datetime import datetime, timezone
import getpass
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import sqlite3
import sys
import tempfile
import uuid

from batch_recover import file_hash, database
from nci_recover import write_json


def activation_scripts(overlay, tree, token, session_file):
    variable=tree+'_path'
    prefix='_nci_'+token.replace('-','')
    q=shlex.quote
    activation=f'''# SOURCE this file in the shell that will run your program.
if [ "${{{prefix}_active-}}" = 1 ]; then
  printf '%s\\n' 'This repair view is already active.' >&2
  return 0
fi
{prefix}_was_set="${{{variable}+x}}"
{prefix}_previous="${{{variable}-}}"
{prefix}_fallback="${{{variable}:-${{default_tree_path-}}}}"
export {variable}={q(str(overlay))}"${{{prefix}_fallback:+;${{{prefix}_fallback}}}}"
{prefix}_expected="${{{variable}}}"
{prefix}_active=1
printf '%s\\n' {q('RECONSTRUCTED DATA VIEW ACTIVE: '+tree+'; see '+str(overlay/'logbook-entry.txt'))} >&2
printf '%s\\n' {q('When finished: source '+q(str(overlay/'deactivate.sh')))} >&2
'''
    close_command=' '.join(q(v) for v in [sys.executable,str(Path(__file__).resolve()),'close','--session-json',str(session_file)])
    deactivation=f'''# SOURCE this file in the same shell; finish using the view first.
if [ "${{{prefix}_active-}}" != 1 ]; then
  printf '%s\\n' 'This repair view is not active in this shell.' >&2
  return 2
fi
if [ "${{{variable}-}}" != "${{{prefix}_expected}}" ]; then
  printf '%s\\n' 'The tree path changed. Deactivate newer repair views first; current settings were preserved.' >&2
  return 2
fi
if ! {close_command}; then return 1; fi
if [ "${{{prefix}_was_set}}" = x ]; then
  export {variable}="${{{prefix}_previous}}"
else
  unset {variable}
fi
unset {prefix}_was_set {prefix}_previous {prefix}_fallback {prefix}_expected {prefix}_active
printf '%s\\n' 'Repair view deactivated; previous tree path restored.' >&2
'''
    return activation,deactivation


def prepare(args):
    db_path=Path(args.database).resolve()
    if not db_path.is_file():
        raise ValueError('repair database does not exist')
    db=database(db_path)
    try:
        return _prepare(args,db_path,db)
    finally:
        db.close()


def _prepare(args,db_path,db):
    row=db.execute('SELECT tree,shot,revision,status,stage,report_json,logbook_text FROM repairs WHERE repair_id=?',(args.repair_id,)).fetchone()
    if not row:
        raise ValueError('repair ID not found; use a repair ID from the batch summary')
    tree,shot,revision,status,stage,report_json,logbook=row
    print(logbook,flush=True)
    if args.acknowledge!=args.repair_id:
        raise ValueError('To prepare this exact repair revision, pass --acknowledge '+args.repair_id)
    if status not in ('proposed','partial'):
        raise ValueError('This registry entry is not an eligible repair proposal: '+status)
    report=json.loads(report_json)
    if report.get('native_validation',{}).get('status')=='not_run' and not args.allow_unvalidated:
        raise ValueError('Native validation was not run; --allow-unvalidated is required in addition to acknowledgement')
    validation=report.get('native_validation',{})
    if validation.get('status')!='not_run' and (validation.get('failures')!=0 or validation.get('retrieved')!=validation.get('selected')):
        raise ValueError('Native validation did not establish successful retrieval')
    if not report.get('source_hashes_verified_unchanged') or not report.get('nci_sha256'):
        raise ValueError('repair integrity was not established')
    if not re.fullmatch('[a-z][a-z0-9_]*',tree):
        raise ValueError('invalid tree name')
    stage=Path(stage).resolve()
    triplet=[]
    for extension in ('tree','datafile','characteristics'):
        files=list(stage.glob('*.'+extension))
        if len(files)!=1:
            raise ValueError('candidate directory does not contain one triplet')
        triplet+=files
    if file_hash(triplet[2])!=report['nci_sha256']:
        raise ValueError('proposed NCI changed since registration')
    # Check both source hashes and staged copies before opening a private view.
    hashes=report['source_hashes']
    if any(not Path(p).exists() or file_hash(p)!=h for p,h in hashes.items()):
        raise ValueError('source inputs changed since this repair was registered; rebuild it')
    for staged in triplet[:2]:
        matching=[h for p,h in hashes.items() if Path(p).name==staged.name]
        if len(set(matching))!=1 or file_hash(staged)!=matching[0]:
            raise ValueError('staged tree/datafile changed since reconstruction')
    token=uuid.uuid4().hex
    overlay=Path(tempfile.mkdtemp(prefix='mds-repair-'+token+'-',dir=args.tmp_root)).resolve()
    os.chmod(overlay,0o700)
    try:
        for path in triplet:
            destination=overlay/path.name
            shutil.copyfile(path,destination)
            if file_hash(destination)!=file_hash(path):
                raise ValueError('copy hash mismatch')
            os.chmod(destination,0o400)
        (overlay/'logbook-entry.txt').write_text(logbook)
        session_file=overlay/'session.json'
        write_json(session_file,dict(session_id=token,repair_id=args.repair_id,database=str(db_path),
            overlay=str(overlay),tree=tree,shot=shot,revision=revision,created_utc=datetime.now(timezone.utc).isoformat()))
        activate,deactivate=activation_scripts(overlay,tree,token,session_file)
        (overlay/'activate.sh').write_text(activate)
        (overlay/'deactivate.sh').write_text(deactivate)
        for name in ('activate.sh','deactivate.sh','session.json','logbook-entry.txt'):
            os.chmod(overlay/name,0o600)
        db.execute('INSERT INTO sessions VALUES (?,?,?,?,?,?)',
            (token,args.repair_id,datetime.now(timezone.utc).isoformat(),None,getpass.getuser(),str(overlay)))
        db.commit()
    except BaseException:
        shutil.rmtree(overlay)
        raise
    finally:
        db.close()
    print('Private view prepared. In your CURRENT shell, run:')
    print('source '+shlex.quote(str(overlay/'activate.sh')))
    print('Then rerun your program. When finished:')
    print('source '+shlex.quote(str(overlay/'deactivate.sh')))
    return overlay


def close(args):
    session_file=Path(args.session_json).resolve()
    state=json.loads(session_file.read_text())
    overlay=Path(state['overlay']).resolve()
    if (session_file!=overlay/'session.json' or not re.fullmatch('[0-9a-f]{32}',state['session_id'])
        or not overlay.name.startswith('mds-repair-'+state['session_id']+'-') or overlay.stat().st_uid!=os.getuid()):
        raise ValueError('invalid owned repair-session directory')
    db=sqlite3.connect(state['database'])
    row=db.execute('SELECT overlay FROM sessions WHERE session_id=? AND closed_utc IS NULL',(state['session_id'],)).fetchone()
    if not row or Path(row[0]).resolve()!=overlay:
        raise ValueError('active session does not match its registry')
    db.execute('UPDATE sessions SET closed_utc=? WHERE session_id=?',
        (datetime.now(timezone.utc).isoformat(),state['session_id']))
    db.commit();db.close()
    shutil.rmtree(overlay)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest='action',required=True)
    cmd=sub.add_parser('prepare')
    cmd.add_argument('--database',required=True)
    cmd.add_argument('--repair-id',required=True)
    cmd.add_argument('--acknowledge')
    cmd.add_argument('--tmp-root',default='/tmp')
    cmd.add_argument('--allow-unvalidated',action='store_true')
    cmd.set_defaults(func=prepare)
    cmd=sub.add_parser('close',help='cleanup only; use deactivate.sh to also restore your shell environment')
    cmd.add_argument('--session-json',required=True)
    cmd.set_defaults(func=close)
    args=p.parse_args()
    try:
        args.func(args)
    except (OSError,ValueError,sqlite3.Error) as exc:
        p.exit(2,str(exc)+'\n')


if __name__=='__main__':main()

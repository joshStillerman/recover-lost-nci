#!/usr/bin/env python3
"""Prepare repaired triplets in a dedicated directory; never write the source archive.

Usage: nci-repair TREE FULL_SHOT_NUMBER [--dry-run]
Only targets with tree+datafile present and characteristics absent are eligible.
"""
import sys
sys.dont_write_bytecode=True
import argparse
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import tempfile
import uuid

os.environ['PYTHONDONTWRITEBYTECODE']='1'

from batch_recover import run_batch,write_json,file_hash
from logbook_client import connect,password_for,post
from logbook_evidence import read_snapshot,save_snapshot
from tree_filename_lookup import FilenameIndex
import repair_artifact
import prepared_triplet


def eligible(files):
    """Refuse existing NCI, even malformed files and dangling symlinks."""
    if 'tree' not in files or not Path(files['tree']).is_file():
        raise ValueError('Refused: target tree file is missing')
    tree=Path(files['tree'])
    if os.path.lexists(tree.with_suffix('.characteristics')):
        raise ValueError('Refused: target already has a characteristics entry; it will not be operated on')
    if 'datafile' not in files or not Path(files['datafile']).is_file():
        raise ValueError('Refused: target datafile is missing')
    if Path(files['datafile'])!=tree.with_suffix('.datafile'):
        raise ValueError('Refused: tree and datafile do not form the same triplet')


def copy_audit(batch,audit,snapshot):
    shutil.copytree(batch,audit,ignore=shutil.ignore_patterns('*.tree','*.datafile','*.characteristics','*.sqlite*'))
    os.chmod(audit,0o700)
    shutil.copyfile(snapshot,audit/'logbook-snapshot.json')
    os.chmod(audit/'logbook-snapshot.json',0o600)


def print_published(treefile,info):
    print('Prepared triplet directory: '+info['directory'])
    print('Characteristics: '+str(Path(info['directory'])/(Path(treefile).stem+'.characteristics')))
    print(f'Logbook entry: DBKEY {info["dbkey"]}; GUID {info["guid"]}')
    print('Repair ID: '+info['repair_id'])
    print('The original archive is unchanged. No view was activated and no program was launched.')
    print('Activate: source /usr/local/cmod/bin/activate-repaired-shots.sh '+info['tree'])
    print('Deactivate: source /usr/local/cmod/bin/activate-repaired-shots.sh --deactivate '+info['tree'])
    print('Omit the tree name to select default_tree_path. Add --server mfedata01.psfc.mit.edu:8000 for distributed access, or --thin to emit TDI for your existing application connection.')


def publication_body(text):
    return text.replace('This is a draft logbook entry. Publication to a logbook is a separate action.',
        'Prepared by nci-repair. The original archive is unchanged; repaired triplets are available only through explicit path activation.')


def publish(treefile,config,password,stage=None,report=None,body=None,run_number=None,directory=None,*,fresh=False):
    directory=Path(directory or config.get('repair_directory',prepared_triplet.DEFAULT_DIRECTORY)).expanduser().resolve()
    paths=prepared_triplet.paths(treefile,directory)
    with prepared_triplet.publication_lock(treefile,directory):
        if fresh and any(os.path.lexists(paths[key]) for key in ('tree','datafile','characteristics','manifest','logbook')):
            raise ValueError('Fresh reconstruction requires an empty destination for this shot: remove its repaired triplet, .repair.json and .repair-logbook.txt first')
        if paths['manifest'].exists():
            preliminary=json.loads(paths['manifest'].read_text())
            if preliminary.get('status')=='published':
                info=prepared_triplet.load(treefile,directory)
                print_published(treefile,info)
                return info
            if paths['manifest'].stat().st_uid!=os.getuid():raise ValueError('Pending publication belongs to another user')
            info=prepared_triplet.load(treefile,directory,committed=False)
        else:
            legacy_paths=repair_artifact.names(treefile)
            if not fresh and legacy_paths['manifest'].exists():
                legacy=repair_artifact.load(treefile)
                report=legacy['reconstruction_report']
                # Reuse the validated reconstruction, but publish current access
                # instructions with a new receipt rather than reusing the old one.
                old_body=legacy['logbook_text'].rsplit('\nRepair ID: '+legacy['repair_id']+'\nCandidate SHA256:',1)[0]
                body=publication_body(report.get('logbook_text',old_body))
                info=prepared_triplet.begin(treefile,legacy_paths['candidate'],report,body,directory,legacy['run'],legacy=legacy)
            else:
                if report is None:raise ValueError('No validated reconstruction is available for publication')
                candidates=list(Path(stage).glob('*.characteristics'))
                if len(candidates)!=1:raise ValueError('Expected one validated NCI candidate')
                info=prepared_triplet.begin(treefile,candidates[0],report,body,directory,run_number)
        sql=config.get('logbook',{})
        if password is None:password=password_for(sql)
        with connect(sql,password,readonly=False) as db:
            key=post(db,info['run'],info['shot'],info['logbook_text'],info['guid'],
                     tree=info['tree'],previous=info.get('previous_logbook_entry'))
        info=prepared_triplet.finish(treefile,directory,info,key)
    print_published(treefile,info)
    return info


def run(args):
    config_path=Path(args.config).expanduser()
    config=json.loads(config_path.read_text()) if config_path.exists() else {}
    library=args.lib or config.get('lib')
    source=args.source or config.get('source') or '.'
    limit=config.get('filename_search_limit',1000)
    index=FilenameIndex(args.tree,source,library,args.tree_path,limit)
    try:
        entries=index.get(args.shot,[])
        if len(entries)!=1:raise ValueError('Refused: missing or ambiguous target tree file')
        files=entries[0];eligible(files)
        tree_path=index.path
    finally:index.close()
    if getattr(args,'check_target',False):
        print('Eligible original shot: '+files['tree'])
        print('Original tree and datafile exist; original characteristics is absent. No files or logbook rows changed.')
        return 0
    fresh=getattr(args,'fresh',False)
    directory=getattr(args,'repair_directory',None) or config.get('repair_directory',prepared_triplet.DEFAULT_DIRECTORY)
    if fresh and not args.dry_run:
        paths=prepared_triplet.paths(files['tree'],directory)
        if any(os.path.lexists(paths[key]) for key in ('tree','datafile','characteristics','manifest','logbook')):
            raise ValueError('Fresh reconstruction requires removing the five existing repaired files for this shot first')
    if not fresh and not args.dry_run and (os.path.lexists(prepared_triplet.paths(files['tree'],directory)['manifest']) or os.path.lexists(repair_artifact.names(files['tree'])['manifest'])):
        try:publish(files['tree'],config,None,directory=directory)
        except Exception as exc:raise RuntimeError('Publication retry failed; pending artifacts were preserved. '+str(exc)) from None
        return 0
    # No password prompt, database access, or output directory for rejected shots.
    work=Path(tempfile.mkdtemp(prefix='nci-repair-work-',dir='/tmp')).resolve()
    print('Working directory: '+str(work),flush=True)
    snapshot=work/'logbook-snapshot.json'
    sql=config.get('logbook',{})
    password=None
    run_number=args.run if args.run is not None else args.shot//config.get('shot_run_divisor',1000)
    try:
        if args.snapshot:
            shutil.copyfile(args.snapshot,snapshot);os.chmod(snapshot,0o600)
        else:
            password=password_for(sql)
            with connect(sql,password) as db:
                evidence=read_snapshot(db,sql.get('server','red.psfc.mit.edu'),max(1,args.shot-limit),
                                       min(2**31-1,args.shot+limit),run_number)
            save_snapshot(snapshot,evidence)
        shots=work/'shots.txt';shots.write_text(str(args.shot)+'\n')
        batch=work/'candidate'
        options=argparse.Namespace(source=str(Path(files['tree']).parent),out=str(batch),shots=str(shots),
            tree=args.tree,mode='proposed',neighbours=1,trend_neighbours=3,interpolation='obvious',
            max_shot_distance=config.get('max_shot_distance'),array_header_bytes='auto',validation='required',
            lib=library,test_intact=False,resume=False,validation_timeout=config.get('validation_timeout',600),
            lookup='filename',tree_path=tree_path,filename_search_limit=limit,logbook_snapshot=str(snapshot),
            logbook_model=args.model or config.get('model'),logbook_endpoint=config.get('model_endpoint','http://127.0.0.1:11434'),
            node_rules=args.node_rules or config.get('node_rules'))
        if args.no_llm:options.logbook_model=None
        result=run_batch(options)
        report=json.loads((batch/'summary.json').read_text())[0]
        if result or report['status']!='proposed':
            raise RuntimeError('No view or logbook entry created: '+report.get('error',report['status']))
        eligible(files)
        for path,expected in report['source_hashes'].items():
            if file_hash(path)!=expected:raise RuntimeError('Inputs changed before publication; rebuild required')
        stage=Path(report['stage'])
        body=publication_body(report['logbook_text'])
        if args.dry_run:
            body='DRY RUN — NO LOGBOOK ENTRY WAS INSERTED OR VOIDED; NO ARCHIVE FILE WAS CHANGED.\n\n'+body
            (stage/'logbook-entry.txt').write_text(body)
            write_json(work/'result.json',dict(dry_run=True,triplet_directory=str(stage),logbook_inserted=False,logbook_voided=False,
                                              archive_changed=False,source_hashes_verified=True))
            print('Dry-run triplet: '+str(stage))
            print('Proposed logbook entry: '+str(stage/'logbook-entry.txt'))
            print('No archive changes, logbook inserts or voids, activation, or program launch.')
            return 0
        history=Path(config.get('history_root','~/.local/state/nci-repair')).expanduser().resolve()
        archive=Path(files['tree']).parent.resolve()
        if history==archive or archive in history.parents:
            raise ValueError('Refused: history directory must be outside the archive')
        history.mkdir(parents=True,exist_ok=True,mode=0o700)
        audit=history/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+args.tree+'-'+str(args.shot)+'-'+uuid.uuid4().hex[:8])
        copy_audit(batch,audit,snapshot)
        eligible(files)
        info=publish(files['tree'],config,password,stage,report,body,run_number,directory,fresh=fresh)
        write_json(audit/'submission.json',info)
        (audit/'logbook-entry.txt').write_text(info['logbook_text'])
        print('Audit records: '+str(audit))
        write_json(work/'result.json',dict(dry_run=False,triplet_directory=info['directory'],
            repair_id=info['repair_id'],dbkey=info['dbkey'],original_archive_changed=False,view_activated=False))
        return 0
    except Exception as exc:
        message=str(exc)
        if password:message=message.replace(password,'[redacted]')
        raise RuntimeError(message+'; diagnostic files: '+str(work)) from None


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tree',type=str.lower)
    parser.add_argument('shot',type=int,help='full MDSplus shot number, e.g. 1000616005')
    parser.add_argument('--dry-run',action='store_true',help='write only temporary files; no logbook writes, activation or archive changes')
    parser.add_argument('--fresh',action='store_true',help='reconstruct from the original tree/datafile; never reuse a prepared or legacy candidate; remove this shot\'s five repaired destination files before publication')
    parser.add_argument('--check-target',action='store_true',help='only verify original tree/datafile exist and characteristics is absent; no output files, SQL or model access')
    parser.add_argument('--config',default=os.environ.get('NCI_REPAIR_CONFIG','~/.config/nci-repair/config.json'))
    parser.add_argument('--source',help='fallback archive directory; existing tree_path/default_tree_path is honored')
    parser.add_argument('--repair-directory',help='dedicated repaired-triplet directory; default /cmod/trees/archives/repaired-shots')
    parser.add_argument('--tree-path',help='explicit MDSplus path/search list or filename mask')
    parser.add_argument('--lib',help='MDSplus library directory')
    parser.add_argument('--run',type=int,help='logbook run; default is shot//1000 for C-Mod shot numbers')
    parser.add_argument('--snapshot',help='use an existing offline logbook snapshot instead of reading SQL Server')
    parser.add_argument('--model',help='optional local Ollama model, requires --node-rules')
    parser.add_argument('--node-rules',help='explicit node/quantity/unit mapping JSON')
    parser.add_argument('--no-llm',action='store_true',help='disable optional LLM even if configured')
    args=parser.parse_args()
    if not re.fullmatch('[a-z][a-z0-9_]*',args.tree) or not 0<args.shot<2**31:
        parser.error('tree must be a simple name and shot must be a positive 32-bit number')
    try:return run(args)
    except Exception as exc:
        parser.exit(1,type(exc).__name__+': '+str(exc)+'\n')


if __name__=='__main__':raise SystemExit(main())

"""Publish only nonstandard repair sidecars; never repair the archive triplet."""
from contextlib import contextmanager
from datetime import datetime,timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import tempfile
import uuid


def sha(path):
    result=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):result.update(block)
    return result.hexdigest()


def names(treefile):
    repair=Path(treefile).with_suffix('.characteristics.repair')
    return dict(candidate=repair,manifest=Path(str(repair)+'.json'),
                logbook=Path(str(repair)+'.logbook.txt'),activate=Path(str(repair)+'.activate.sh'),
                lock=Path(str(repair)+'.lock'))


def sourced_script(function,body,path,forward_args=False):
    """Executable shell script whose guarded body runs only when sourced."""
    instruction='Use your current shell: source '+shlex.quote(str(path))
    return f'''#!/bin/sh
# nci-repair generated shell script v2
{function}() {{
  _nci_is_sourced=1
  if [ -n "${{BASH_VERSION-}}" ]; then
    if [ "${{BASH_SOURCE-}}" = "$0" ]; then _nci_is_sourced=0; fi
  elif [ -n "${{ZSH_VERSION-}}" ]; then
    case "${{ZSH_EVAL_CONTEXT-}}" in *:file:*) ;; *) _nci_is_sourced=0 ;; esac
  else
    case "${{0##*/}}" in {shlex.quote(Path(path).name)}) _nci_is_sourced=0 ;; esac
  fi
  if [ "$_nci_is_sourced" != 1 ]; then
    printf '%s\\n' {shlex.quote(instruction)} >&2
    unset _nci_is_sourced
    return 2
  fi
  unset _nci_is_sourced
{body}
}}
{function}{' "$@"' if forward_args else ''}
'''


def activation_payload(treefile,info):
    command=' '.join(shlex.quote(v) for v in ['/usr/bin/env','python3',info['helper'],'shell',info['tree'],str(info['shot']),
                    '--source',str(Path(treefile).parent),'--repair-id',info['repair_id']])
    legacy=('# SOURCE this file in the shell that will run your program.\n'
            '_nci_repair_code=$('+command+') || return $?\n'
            'eval "$_nci_repair_code"\nunset _nci_repair_code\n')
    body=('_nci_repair_code=$('+command+') || return $?\n'
          'eval "$_nci_repair_code"\n_nci_wrapper_status=$?\nunset _nci_repair_code\nreturn "$_nci_wrapper_status"')
    return sourced_script('_nci_repair_stage_and_activate',body,names(treefile)['activate']),legacy


def refresh_activation(treefile,info):
    """Upgrade our generated launcher, preserving the candidate and logbook."""
    path=names(treefile)['activate'];script,legacy=activation_payload(treefile,info)
    if os.path.lexists(path):
        existing=regular(path)
        if existing.stat().st_uid!=os.getuid():raise ValueError('Generated activation launcher belongs to another user')
        if existing.read_text() not in (legacy,script):raise ValueError('Activation launcher was modified; refusing to replace it')
    mode=info['metadata_mode']|((info['metadata_mode']&0o444)>>2)
    atomic_bytes(path,script.encode(),replace=path.exists(),mode=mode,gid=info['file_gid'],acl_source=treefile)


def regular(path):
    path=Path(path)
    if not stat.S_ISREG(path.lstat().st_mode):raise ValueError('Expected a regular, non-symlink file: '+str(path))
    return path


def eligible(treefile):
    treefile=regular(treefile)
    regular(treefile.with_suffix('.datafile'))
    if os.path.lexists(treefile.with_suffix('.characteristics')):
        raise ValueError('Refused: standard characteristics entry exists; target is not eligible')


@contextmanager
def publication_lock(treefile):
    eligible(treefile)
    descriptor=os.open(names(treefile)['lock'],os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
    try:
        if os.fstat(descriptor).st_uid!=os.getuid():raise ValueError('Publication lock is not owned by this user')
        fcntl.flock(descriptor,fcntl.LOCK_EX|fcntl.LOCK_NB)
        eligible(treefile)
        yield
    finally:os.close(descriptor)


def atomic_json(path,value,replace=False,mode=0o644,gid=None,acl_source=None):
    payload=(json.dumps(value,indent=2,ensure_ascii=False)+'\n').encode()
    atomic_bytes(path,payload,replace=replace,mode=mode,gid=gid,acl_source=acl_source)


def atomic_bytes(path,payload,replace=False,mode=0o644,gid=None,acl_source=None):
    path=Path(path)
    fd,temporary=tempfile.mkstemp(prefix='.'+path.name+'.',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as stream:
            stream.write(payload);stream.flush();os.fsync(stream.fileno())
        if gid is not None and os.stat(temporary).st_gid!=gid:
            try:os.chown(temporary,-1,gid)
            except PermissionError:
                if not mode&0o004:raise
        if acl_source is not None and hasattr(os,'listxattr'):
            if 'system.posix_acl_access' in os.listxattr(acl_source):
                os.setxattr(temporary,'system.posix_acl_access',os.getxattr(acl_source,'system.posix_acl_access'))
        # chmod also constrains the POSIX ACL mask to the intended read bits.
        os.chmod(temporary,mode)
        if replace:
            regular(path)
            os.replace(temporary,path)
        else:os.link(temporary,path)
        directory=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(directory)
        finally:os.close(directory)
    finally:
        if os.path.exists(temporary):os.unlink(temporary)


def load(treefile,committed=True):
    eligible(treefile)
    paths=names(treefile)
    info=json.loads(regular(paths['manifest']).read_text())
    if info.get('format')!='nci-repair-artifact-v1':raise ValueError('Unsupported repair manifest')
    if not re.fullmatch('[a-z][a-z0-9_]*',info['tree']) or not 0<info['shot']<2**31:
        raise ValueError('Invalid tree/shot in repair manifest')
    if not re.fullmatch('[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}',info['guid']):
        raise ValueError('Invalid publication GUID')
    if info['tree_file']!=Path(treefile).name:raise ValueError('Repair manifest refers to a different tree file')
    for extension in ('tree','datafile'):
        source=Path(treefile).with_suffix('.'+extension)
        if sha(regular(source))!=info['source_hashes'][extension]:raise ValueError('Archive source changed: '+str(source))
    if committed:
        if info.get('status')!='published' or not info.get('dbkey'):raise ValueError('Repair publication is not committed')
        candidate=paths['candidate']
    else:
        candidate=Path(str(paths['candidate'])+'.pending-'+info['guid'])
    if sha(regular(candidate))!=info['nci_sha256']:raise ValueError('Repair candidate hash mismatch')
    validation=info.get('native_validation',{})
    if validation.get('failures')!=0 or validation.get('retrieved')!=validation.get('selected'):
        raise ValueError('Native validation did not pass')
    return info


def begin(treefile,stage,report,body,helper):
    eligible(treefile);paths=names(treefile)
    if any(os.path.lexists(paths[name]) for name in ('candidate','manifest','logbook','activate')):
        raise ValueError('Repair sidecar already exists; refusing to overwrite')
    validation=report.get('native_validation',{})
    if validation.get('failures')!=0 or validation.get('retrieved')!=validation.get('selected') or not report.get('source_hashes_verified_unchanged'):
        raise ValueError('A source-verified, natively validated proposal is required')
    candidates=list(Path(stage).glob('*.characteristics'))
    if len(candidates)!=1 or sha(candidates[0])!=report['nci_sha256']:
        raise ValueError('Staged candidate does not match the validated report')
    guid=str(uuid.uuid4())
    repair_id=f'{report["tree"]}-{report["shot"]}-{uuid.UUID(guid).hex[:12]}'
    body+='\nRepair ID: '+repair_id+'\nCandidate SHA256: '+report['nci_sha256']+'\n'
    body+='Candidate: '+str(paths['candidate'])+'\n'
    body+='The archive standard characteristics remains absent. Publication must complete and its manifest be committed before explicit opt-in activation.\n'
    read_mode=(Path(treefile).stat().st_mode & Path(treefile).with_suffix('.datafile').stat().st_mode & 0o444)|0o400
    info=dict(format='nci-repair-artifact-v1',status='pending',tree=report['tree'],shot=report['shot'],
        tree_file=Path(treefile).name,repair_id=repair_id,guid=guid,dbkey=None,run=report['shot']//1000,
        source_hashes={ext:sha(Path(treefile).with_suffix('.'+ext)) for ext in ('tree','datafile')},
        nci_sha256=report['nci_sha256'],native_validation=validation,counts=report.get('counts',{}),
        caveats=report.get('caveats',[]),logbook_text=body,helper=str(helper),metadata_mode=read_mode|0o200,
        file_gid=Path(treefile).stat().st_gid,
        created_utc=datetime.now(timezone.utc).isoformat(),reconstruction_report=report)
    pending=Path(str(paths['candidate'])+'.pending-'+guid)
    # Source bytes are copied, never linked into the temporary usable triplet.
    atomic_bytes(pending,candidates[0].read_bytes(),mode=read_mode,gid=info['file_gid'],acl_source=treefile)
    atomic_json(paths['manifest'],info,mode=info['metadata_mode'],gid=info['file_gid'],acl_source=treefile)
    return info


def finish(treefile,info,dbkey):
    load(treefile,committed=False)
    paths=names(treefile)
    pending=Path(str(paths['candidate'])+'.pending-'+info['guid'])
    if os.path.lexists(paths['candidate']):
        if sha(regular(paths['candidate']))!=info['nci_sha256']:raise ValueError('Conflicting repair candidate exists')
    else:os.link(pending,paths['candidate'])
    text=info['logbook_text']+f'\nLogbook DBKEY: {dbkey}; GUID: {info["guid"]}\n'
    for key,payload in [('logbook',text.encode())]:
        if os.path.lexists(paths[key]):
            if regular(paths[key]).read_bytes()!=payload:raise ValueError('Conflicting repair sidecar: '+str(paths[key]))
        else:atomic_bytes(paths[key],payload,mode=info['metadata_mode'],gid=info['file_gid'],acl_source=treefile)
    refresh_activation(treefile,info)
    info=dict(info,status='published',dbkey=int(dbkey),published_utc=datetime.now(timezone.utc).isoformat())
    atomic_json(paths['manifest'],info,replace=True,mode=info['metadata_mode'],gid=info['file_gid'],acl_source=treefile)
    # Keep the nonstandard pending copy for safe retry/audit; no standard NCI is created here.
    return info

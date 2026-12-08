"""Durable repaired triplets in a dedicated directory; source archive is read-only."""
from contextlib import contextmanager
from datetime import datetime,timezone
import fcntl
import json
import os
from pathlib import Path
import shutil
import tempfile
import uuid

from repair_artifact import atomic_bytes,atomic_json,eligible,regular,sha

DEFAULT_DIRECTORY='/cmod/trees/archives/repaired-shots'


def paths(source,directory):
    stem=Path(source).stem;directory=Path(directory)
    return {**{ext:directory/(stem+'.'+ext) for ext in ('tree','datafile','characteristics')},
            'manifest':directory/(stem+'.repair.json'),'logbook':directory/(stem+'.repair-logbook.txt'),
            'lock':directory/(stem+'.repair.lock')}


@contextmanager
def publication_lock(source,directory):
    eligible(source)
    directory=Path(directory).resolve()
    if directory==Path(source).resolve().parent:raise ValueError('Repaired triplets must be outside the original shot directory')
    existed=directory.exists()
    directory.mkdir(parents=True,exist_ok=True,mode=0o755)
    if not existed:directory.chmod(0o755)
    marker=directory/'.nci-repaired-directory.json'
    if not marker.exists():
        try:atomic_json(marker,dict(format='nci-prepared-directory-v2'))
        except FileExistsError:pass
    if json.loads(regular(marker).read_text()).get('format')!='nci-prepared-directory-v2':raise ValueError('Unexpected repaired-directory marker')
    fd=os.open(paths(source,directory)['lock'],os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
    try:
        if os.fstat(fd).st_uid!=os.getuid():raise ValueError('Publication lock belongs to another maintainer')
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        eligible(source)
        yield directory
    finally:os.close(fd)


def copy_verified(source,destination,expected,mode,gid):
    """Copy source bytes; exclusive publication never replaces another file."""
    destination=Path(destination)
    if os.path.lexists(destination):
        if sha(regular(destination))!=expected:raise ValueError('Conflicting repaired file: '+str(destination))
        return
    fd,name=tempfile.mkstemp(prefix='.copy-',dir=destination.parent);os.close(fd)
    try:
        shutil.copyfile(source,name)
        if sha(name)!=expected:raise ValueError('Source changed during repaired-triplet copy')
        if os.stat(name).st_gid!=gid:
            try:os.chown(name,-1,gid)
            except PermissionError:
                if not mode&0o004:raise
        if hasattr(os,'listxattr') and 'system.posix_acl_access' in os.listxattr(source):
            os.setxattr(name,'system.posix_acl_access',os.getxattr(source,'system.posix_acl_access'))
        os.chmod(name,mode)
        with open(name,'rb') as stream:os.fsync(stream.fileno())
        os.link(name,destination)
    finally:
        if os.path.exists(name):os.unlink(name)


def load(source,directory,committed=True):
    eligible(source);p=paths(source,directory)
    info=json.loads(regular(p['manifest']).read_text())
    if info.get('format')!='nci-prepared-triplet-v2' or Path(info['source_tree'])!=Path(source).resolve():
        raise ValueError('Unexpected prepared-triplet manifest')
    if str(uuid.UUID(info['guid']))!=info['guid']:raise ValueError('Invalid publication GUID')
    for ext in ('tree','datafile'):
        if sha(regular(Path(source).with_suffix('.'+ext)))!=info['hashes'][ext]:raise ValueError('Original source changed: '+ext)
    validation=info['native_validation']
    if validation.get('failures')!=0 or validation.get('selected')!=validation.get('retrieved'):
        raise ValueError('Prepared candidate lacks successful native validation')
    if committed:
        if info['status']!='published' or not info.get('dbkey'):raise ValueError('Prepared triplet publication is not committed')
        selected=p
    else:
        pending=Path(directory)/('.pending-'+Path(source).stem+'-'+info['guid'])
        selected={ext:pending/p[ext].name for ext in ('tree','datafile','characteristics')}
    for ext in ('tree','datafile','characteristics'):
        if sha(regular(selected[ext]))!=info['hashes'][ext]:raise ValueError('Prepared-triplet hash mismatch: '+ext)
    return info


def begin(source,candidate,report,body,directory,run,legacy=None):
    eligible(source);p=paths(source,directory)
    if any(os.path.lexists(p[name]) for name in ('manifest','tree','datafile','characteristics','logbook')):
        raise ValueError('Prepared files already exist without an eligible resumable manifest')
    validation=report.get('native_validation',{})
    if validation.get('failures')!=0 or validation.get('retrieved')!=validation.get('selected') or not report.get('source_hashes_verified_unchanged'):
        raise ValueError('A source-verified, natively validated reconstruction is required')
    if sha(regular(candidate))!=report['nci_sha256']:raise ValueError('Candidate differs from validated reconstruction')
    source_hashes={}
    for ext in ('tree','datafile'):
        origin=Path(source).with_suffix('.'+ext)
        key=report.get('source_files',{}).get(ext,str(origin))
        expected=report.get('source_hashes',{}).get(key)
        if expected is None and legacy:expected=legacy.get('source_hashes',{}).get(ext)
        if expected is None:raise ValueError('Validated report lacks source hash: '+ext)
        if sha(regular(origin))!=expected:raise ValueError('Source changed since native validation: '+ext)
        source_hashes[ext]=expected
    guid=str(uuid.uuid4())
    repair_id=legacy['repair_id'] if legacy else f'{report["tree"]}-{report["shot"]}-{uuid.UUID(guid).hex[:12]}'
    body+=f'\nRepair ID: {repair_id}\nCandidate SHA256: {report["nci_sha256"]}\nPrepared triplet: {Path(directory).resolve()}\n'
    body+='The original archive is unchanged. Repaired files have normal names only in the dedicated repaired-shots directory; explicit path activation is required.\n'
    if legacy:body+=f'Supersedes logbook DBKEY {legacy["dbkey"]}; GUID {legacy["guid"]}.\n'
    info=dict(format='nci-prepared-triplet-v2',status='pending',tree=report['tree'],shot=report['shot'],run=run,
        source_tree=str(Path(source).resolve()),directory=str(Path(directory).resolve()),repair_id=repair_id,guid=guid,
        dbkey=None,logbook_text=body,nci_sha256=report['nci_sha256'],
        native_validation=validation,counts=report.get('counts',{}),caveats=report.get('caveats',[]),reconstruction_report=report,
        hashes=dict(source_hashes,characteristics=sha(candidate)),
        created_utc=datetime.now(timezone.utc).isoformat(),legacy_import=bool(legacy))
    if legacy:info['previous_logbook_entry']=dict(dbkey=legacy['dbkey'],guid=legacy['guid'])
    info['file_gid']=Path(source).stat().st_gid
    info['read_mode']=(Path(source).stat().st_mode&Path(source).with_suffix('.datafile').stat().st_mode&0o444)|0o400
    pending=Path(directory)/('.pending-'+Path(source).stem+'-'+guid)
    pending.mkdir(mode=0o700)
    for ext,origin in [('tree',source),('datafile',Path(source).with_suffix('.datafile')),('characteristics',candidate)]:
        copy_verified(origin,pending/p[ext].name,info['hashes'][ext],info['read_mode'],info['file_gid'])
    descriptor=os.open(pending,os.O_RDONLY|os.O_DIRECTORY)
    try:os.fsync(descriptor)
    finally:os.close(descriptor)
    atomic_json(p['manifest'],info,mode=info['read_mode']|0o200,gid=info['file_gid'],acl_source=source)
    return info


def finish(source,directory,info,dbkey):
    load(source,directory,committed=False);p=paths(source,directory)
    pending=Path(directory)/('.pending-'+Path(source).stem+'-'+info['guid'])
    # Publish .tree last so the tree search cannot find a partial triplet.
    for ext in ('datafile','characteristics','tree'):
        if os.path.lexists(p[ext]):
            if sha(regular(p[ext]))!=info['hashes'][ext]:raise ValueError('Conflicting prepared triplet: '+ext)
        else:os.link(pending/p[ext].name,p[ext])
    text=info['logbook_text']+f'\nLogbook DBKEY {dbkey}; GUID {info["guid"]}\nPrepared directory: {info["directory"]}\n'
    if p['logbook'].exists():
        if regular(p['logbook']).read_text()!=text:raise ValueError('Conflicting prepared caveats file')
    else:atomic_bytes(p['logbook'],text.encode(),mode=info['read_mode']|0o200,gid=info['file_gid'],acl_source=source)
    info=dict(info,status='published',dbkey=int(dbkey),published_utc=datetime.now(timezone.utc).isoformat())
    atomic_json(p['manifest'],info,replace=True,mode=info['read_mode']|0o200,gid=info['file_gid'],acl_source=source)
    shutil.rmtree(pending)
    return info

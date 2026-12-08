#!/usr/bin/env python3
"""Install access-only helpers and managed system-wide Bash/Zsh startup hooks."""
import argparse
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid

BEGIN='# >>> nci-repair shell functions >>>'
END='# <<< nci-repair shell functions <<<'


def digest(data):return hashlib.sha256(data).hexdigest()


def block(function_file):
    source=shlex.quote(str(function_file))
    return BEGIN+'\nif [ -r '+source+' ]; then\n  . '+source+'\nfi\n'+END


def rendered_functions(prefix,package):
    prefix=Path(prefix)
    text=(Path(package)/'repaired-shots-functions.sh').read_text()
    text=text.replace('NCI_REPAIR_ENTRYPOINT=/usr/local/cmod/bin/activate-repaired-shots.sh',
                      'NCI_REPAIR_ENTRYPOINT='+shlex.quote(str(prefix/'bin/activate-repaired-shots.sh')))
    return text.replace('NCI_REPAIR_SHARED_LIB=/usr/local/cmod/lib/nci-repair-access',
                        'NCI_REPAIR_SHARED_LIB='+shlex.quote(str(prefix/'lib/nci-repair-access')))


def managed_text(original,hook):
    starts=original.count(BEGIN);ends=original.count(END)
    if starts==ends==0:
        return original+('' if not original or original.endswith('\n') else '\n')+'\n'+hook+'\n'
    if starts!=1 or ends!=1 or original.index(BEGIN)>original.index(END):
        raise ValueError('Malformed or repeated managed startup block; no changes made')
    start=original.index(BEGIN);end=original.index(END)+len(END)
    return original[:start]+hook+original[end:]


def startup_paths(etc):
    paths=[etc/'profile',etc/'profile.d/nci-repaired-shots.sh']
    paths += [etc/name for name in ('bash.bashrc','bashrc') if (etc/name).exists()]
    if (etc/'zsh').is_dir():paths.append(etc/'zsh/zshrc')
    elif (etc/'zshrc').exists() or sys.platform=='darwin' or shutil.which('zsh'):
        paths.append(etc/'zshrc')
    return paths


def plan(etc,prefix,package):
    function_file=etc/'profile.d/nci-repaired-shots.sh'
    hook=block(function_file);changes=[]
    for path in startup_paths(etc):
        # Refuse unexpected redirection before changing any startup file.
        for parent in path.parents:
            if parent==etc.parent:break
            if parent.is_symlink():raise ValueError('Startup directory is a symlink: '+str(parent))
        if path.is_symlink():raise ValueError('Startup file is a symlink: '+str(path))
        old=path.read_bytes() if path.exists() else None
        if old is not None and not stat.S_ISREG(path.stat().st_mode):raise ValueError('Startup path is not a regular file: '+str(path))
        text=(old or b'').decode('utf-8',errors='surrogateescape')
        if path.name=='nci-repaired-shots.sh' and text and BEGIN not in text:
            raise ValueError('Refused to overwrite an unrelated profile.d file: '+str(path))
        payload=(BEGIN+'\n'+rendered_functions(prefix,package).rstrip()+'\n'+END) if path==function_file else hook
        new=managed_text(text,payload).encode('utf-8',errors='surrogateescape')
        if old!=new:changes.append(dict(path=path,old=old,new=new))
    return changes


def replace(path,payload,reference=None,owner=None):
    path=Path(path);existed=path.parent.exists()
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o755)
    if not existed:path.parent.chmod(0o755)
    fd,temporary=tempfile.mkstemp(prefix='.nci-shell-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as stream:
            stream.write(payload);stream.flush();os.fsync(stream.fileno())
        if reference is not None:
            shutil.copystat(reference,temporary,follow_symlinks=False)
            if owner is not None and (os.stat(temporary).st_uid,os.stat(temporary).st_gid)!=owner:
                os.chown(temporary,*owner)
        else:os.chmod(temporary,0o644)
        # Invalidate precompiled Zsh startup caches by recording the new content time.
        os.utime(temporary,None)
        os.replace(temporary,path)
        directory=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(directory)
        finally:os.close(directory)
    finally:
        if os.path.exists(temporary):os.unlink(temporary)


def verify_package(package):
    checks={name:checksum for checksum,name in (line.split('  ',1) for line in (package/'SHA256SUMS').read_text().splitlines())}
    required=['install-shared-access.sh','install_global_shell_functions.py','repaired-shots-functions.sh',
              'activate-repaired-shots.sh','repair_access.py','native_validate.py','repair_mdsip_server.py']
    for name in required:
        if digest((package/name).read_bytes())!=checks.get(name):raise ValueError('Checksum mismatch: '+name)


def verify_shared(prefix,package):
    prefix=Path(prefix);package=Path(package)
    for name in ('repair_access.py','native_validate.py','repair_mdsip_server.py','activate-repaired-shots.sh','repaired-shots-functions.sh'):
        installed=prefix/('bin' if name=='activate-repaired-shots.sh' else 'lib/nci-repair-access')/name
        expected=rendered_functions(prefix,package).encode() if name=='repaired-shots-functions.sh' else (package/name).read_bytes()
        if not installed.is_file() or installed.read_bytes()!=expected:
            raise ValueError('Shared access file missing/outdated; run install-shared-access.sh first: '+str(installed))


def install(prefix,etc,package,dry_run=False,hooks_only=False):
    prefix=Path(prefix).absolute();etc=Path(etc).resolve();package=Path(package).resolve()
    if any(c in str(prefix) for c in ('\n','\r')):raise ValueError('Invalid shared prefix')
    if not dry_run and etc==Path('/etc').resolve() and os.geteuid()!=0:
        raise PermissionError('System startup hooks require root; run this installer with sudo')
    verify_package(package)
    changes=plan(etc,prefix,package)
    if dry_run:
        if not hooks_only:print('Would install access-only helpers in '+str(prefix))
        for row in changes:print('Would update '+str(row['path']))
        return dict(dry_run=True,files=[str(row['path']) for row in changes])
    if hooks_only:verify_shared(prefix,package)
    else:
        result=subprocess.run(['sh',str(package/'install-shared-access.sh'),str(prefix)],check=True,text=True,capture_output=True)
        print(result.stdout,end='')
    if not changes:
        print('System shell hooks already current; no startup files changed.')
        return dict(changed=0,backup=None)
    backup=etc/'nci-repair-shell-backups'/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex[:8])
    backup.mkdir(parents=True,mode=0o700)
    backup.parent.chmod(0o700)
    records=[]
    for row in changes:
        path=row['path'];saved=backup/path.relative_to(etc)
        owner=None
        if row['old'] is not None:
            saved.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(path,saved)
            info=path.stat();owner=(info.st_uid,info.st_gid)
        row['saved']=saved if row['old'] is not None else None;row['owner']=owner
        records.append(dict(path=str(path),existed=row['old'] is not None,before_sha256=digest(row['old']) if row['old'] is not None else None,after_sha256=digest(row['new'])))
    (backup/'manifest.json').write_text(json.dumps(dict(files=records),indent=2)+'\n')
    applied=[]
    try:
        for row in changes:
            path=row['path']
            current=path.read_bytes() if path.exists() else None
            if current!=row['old']:raise ValueError('Startup file changed during installation: '+str(path))
            replace(path,row['new'],row['saved'],row['owner']);applied.append(row)
    except Exception:
        for row in reversed(applied):
            if row['path'].read_bytes()!=row['new']:continue
            if row['old'] is None:row['path'].unlink()
            else:replace(row['path'],row['old'],row['saved'],row['owner'])
        raise
    print('Startup backups: '+str(backup))
    for row in changes:print('Installed hook: '+str(row['path']))
    print('Open a new Bash/Zsh session, or source '+str(etc/'profile.d/nci-repaired-shots.sh')+' once in the current shell.')
    return dict(changed=len(changes),backup=str(backup))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prefix',default='/usr/local/cmod')
    parser.add_argument('--etc-dir',default='/etc',help='alternate system-config root for isolated testing')
    parser.add_argument('--dry-run',action='store_true')
    parser.add_argument('--hooks-only',action='store_true',help='verify shared code and install only local startup hooks')
    args=parser.parse_args()
    try:install(args.prefix,args.etc_dir,Path(__file__).resolve().parent,args.dry_run,args.hooks_only)
    except (OSError,ValueError,subprocess.CalledProcessError) as exc:
        detail=exc.stderr if isinstance(exc,subprocess.CalledProcessError) and exc.stderr else str(exc)
        parser.exit(1,detail.rstrip()+'\n')


if __name__=='__main__':main()

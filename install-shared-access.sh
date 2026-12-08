#!/bin/sh
# Access-only code: no SQL credentials, archive writes, models or repair jobs.
set -eu
package_directory=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
shared_prefix=${1:-/usr/local/cmod}
python3 - "$package_directory" "$shared_prefix" <<'PY'
import hashlib,os,shlex
from pathlib import Path
import sys,tempfile
package=Path(sys.argv[1]);prefix=Path(sys.argv[2])
checks=dict((name,checksum) for checksum,name in (line.split('  ',1) for line in (package/'SHA256SUMS').read_text().splitlines()))
files=['repair_access.py','repair_mdsip_server.py','native_validate.py','repaired-shots-functions.sh']
for name in files+['activate-repaired-shots.sh']:
    if hashlib.sha256((package/name).read_bytes()).hexdigest()!=checks[name]:raise SystemExit('Checksum mismatch: '+name)
directory=prefix/'lib/nci-repair-access';binary=prefix/'bin'
if not prefix.exists():prefix.mkdir(parents=True,mode=0o755);prefix.chmod(0o755)
for target in (prefix/'lib',directory,binary):
    existed=target.exists()
    target.mkdir(parents=True,exist_ok=True)
    if not existed:target.chmod(0o755)
for name in files+['activate-repaired-shots.sh']:
    target=(binary/name) if name=='activate-repaired-shots.sh' else directory/name
    payload=(package/name).read_bytes()
    if name=='repaired-shots-functions.sh':
        text=payload.decode()
        text=text.replace('NCI_REPAIR_ENTRYPOINT=/usr/local/cmod/bin/activate-repaired-shots.sh',
                          'NCI_REPAIR_ENTRYPOINT='+shlex.quote(str(binary/'activate-repaired-shots.sh')))
        text=text.replace('NCI_REPAIR_SHARED_LIB=/usr/local/cmod/lib/nci-repair-access',
                          'NCI_REPAIR_SHARED_LIB='+shlex.quote(str(directory)))
        payload=text.encode()
    fd,temporary=tempfile.mkstemp(prefix='.nci-install-',dir=target.parent)
    try:
        with os.fdopen(fd,'wb') as stream:stream.write(payload)
        os.chmod(temporary,0o755 if name=='activate-repaired-shots.sh' else 0o644)
        os.replace(temporary,target)
    finally:
        if os.path.exists(temporary):os.unlink(temporary)
print('Shared entrypoint: '+str(binary/'activate-repaired-shots.sh'))
print('Access-only helpers: '+str(directory))
print('Shell functions: '+str(directory/'repaired-shots-functions.sh'))
PY

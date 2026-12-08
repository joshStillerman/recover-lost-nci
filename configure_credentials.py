#!/usr/bin/env python3
"""Save the supplied SQL credential in a user-owned mode-600 file."""
import argparse
import getpass
import json
import os
from pathlib import Path

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--out',default='~/.config/nci-repair/logbook-credentials.json')
args=parser.parse_args()
path=Path(args.out).expanduser()
path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
password=getpass.getpass('Logbook password for jas: ')
descriptor=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
with os.fdopen(descriptor,'w') as stream:json.dump(dict(password=password),stream)
del password
print('Saved owner-only credentials: '+str(path))

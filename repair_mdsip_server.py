#!/usr/bin/env python3
"""Loopback MDSip listener with a new OS process for every connection."""
import argparse
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import tempfile

from native_validate import find_library_dir


def serve(port=0,hosts=None,library=None):
    directory=find_library_dir(library)
    executable=directory.parent/'bin/mdsip'
    if not executable.is_file():raise ValueError('mdsip executable not found')
    root=Path(tempfile.mkdtemp(prefix='nci-repair-endpoint-',dir='/tmp'))
    os.chmod(root,0o700)
    if hosts is None:
        hosts=root/'mdsip.hosts'
        hosts.write_text('*@127.0.0.1 | SELF\n*@localhost | SELF\n')
        hosts.chmod(0o600)
    children=[];stopping=False
    def stop(*_):
        nonlocal stopping
        stopping=True
    old={sig:signal.signal(sig,stop) for sig in (signal.SIGTERM,signal.SIGINT)}
    try:
        with socket.socket() as listener,(root/'workers.log').open('a') as log:
            listener.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
            listener.bind(('127.0.0.1',port));listener.listen(16);listener.settimeout(0.5)
            print(json.dumps(dict(endpoint='127.0.0.1:'+str(listener.getsockname()[1]),log=str(root/'workers.log'),
                                  isolation='one OS process per connection')),flush=True)
            while not stopping:
                children=[child for child in children if child.poll() is None]
                try:connection,_=listener.accept()
                except socket.timeout:continue
                with connection:
                    # TCP single mode reads/writes the connected socket on fd 0.
                    # Keep diagnostic printf output away from the protocol stream.
                    # Numeric -p avoids requiring an /etc/services entry; single
                    # mode uses the inherited connected socket, not a listener.
                    children.append(subprocess.Popen([str(executable),'-p','8000','-h',str(hosts)],stdin=connection,stdout=log,stderr=log))
    finally:
        for child in children:
            if child.poll() is None:child.terminate()
        for child in children:
            try:child.wait(timeout=5)
            except subprocess.TimeoutExpired:child.kill();child.wait()
        for sig,handler in old.items():signal.signal(sig,handler)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port',type=int,default=0);parser.add_argument('--hosts');parser.add_argument('--lib')
    args=parser.parse_args();serve(args.port,args.hosts,args.lib)

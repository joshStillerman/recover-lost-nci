#!/usr/bin/env python3
"""Isolated native route test. Copies inputs; uses fake logbook receipt, no SQL/LLM."""
import argparse
import ctypes as C
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time

from native_validate import Dsc,XD,find_library_dir,verify_abi
import repair_artifact as artifact
import repair_access as access


class Local:
    def __init__(self):
        directory=find_library_dir();verify_abi(directory)
        suffix='.dylib' if sys.platform=='darwin' else '.so'
        self.tdi=C.CDLL(str(directory/('libTdiShr'+suffix)))
        self.mds=C.CDLL(str(directory/('libMdsShr'+suffix)))
        self.tdi.TdiExecute.argtypes=[C.POINTER(Dsc)]
        self.mds.MdsFree1Dx.argtypes=[C.POINTER(XD),C.c_void_p]

    def get(self,expression):
        raw=C.create_string_buffer(expression.encode());descriptor=Dsc(len(expression),14,1,C.addressof(raw));out=XD(0,24,192,None,0)
        try:
            status=self.tdi.TdiExecute(C.byref(descriptor),C.byref(out),C.c_void_p(1))
            if not status&1:raise ValueError(f'TDI status {status}: {expression[:100]}')
            if not out.pointer:raise ValueError('Empty result')
            result=Dsc.from_address(out.pointer);payload=C.string_at(result.pointer,result.length)
            if result.dtype==14:return payload.decode()
            if result.dtype in (52,53):return struct.unpack('=f' if result.dtype==52 else '=d',payload)[0]
            return int.from_bytes(payload,sys.byteorder,signed=result.dtype>=6)
        finally:self.mds.MdsFree1Dx(C.byref(out),None)


def read_record(connection):
    status=connection.get('TreeOpen("spectroscopy",1000616005,1)')
    if not status&1:raise ValueError('TreeOpen did not succeed')
    try:return connection.get('data(\\TOP.CHROMEX.CAMAC:TIME_START)')
    finally:connection.get('TreeClose("spectroscopy",1000616005)')


def missing(connection):
    try:read_record(connection)
    except ValueError:return True
    return False


def run(args):
    library=find_library_dir();os.environ['MDSPLUS_DIR']=str(library.parent)
    os.environ['MDS_PATH']=str(library.parent/'tdi')
    if args.read:
        print(json.dumps(dict(value=read_record(Local()))));return
    import contextlib,io
    import prepared_triplet as prepared
    root=Path(tempfile.mkdtemp(prefix='nci-persistent-route-',dir='/tmp'))
    archive=root/'original';archive.mkdir();directory=root/'repaired-shots'
    for extension in ('tree','datafile'):
        shutil.copyfile(Path(args.source)/('spectroscopy_1000616005.'+extension),archive/('spectroscopy_1000616005.'+extension))
    source=archive/'spectroscopy_1000616005.tree'
    original={p.name:artifact.sha(p) for p in archive.iterdir()}
    stage=Path(args.stage);report=json.loads((stage/'report.json').read_text())
    with prepared.publication_lock(source,directory):
        info=prepared.begin(source,stage/source.with_suffix('.characteristics').name,report,report['logbook_text'],directory,1000616)
        prepared.finish(source,directory,info,2147483000)
    prepared_before={p.name:artifact.sha(p) for p in directory.iterdir() if p.is_file()}
    validation_stage=root/'validation';validation_stage.mkdir()
    for extension in ('tree','datafile','characteristics'):
        shutil.copyfile(directory/('spectroscopy_1000616005.'+extension),validation_stage/('spectroscopy_1000616005.'+extension))
    shutil.copyfile(stage/'manifest.json',validation_stage/'manifest.json')
    validation=subprocess.run([sys.executable,str(Path(__file__).with_name('native_validate.py')),'--stage',str(validation_stage)],capture_output=True,text=True)
    if validation.returncode:raise ValueError(validation.stdout+validation.stderr)
    with socket.socket() as temporary:temporary.bind(('127.0.0.1',0));port=temporary.getsockname()[1]
    hosts=root/'mdsip.hosts';hosts.write_text('*@127.0.0.1 | SELF\n*@localhost | SELF\n')
    env=dict(os.environ,spectroscopy_path=str(archive))
    log=(root/'mdsip.log').open('w')
    server=subprocess.Popen([sys.executable,str(Path(__file__).with_name('repair_mdsip_server.py')),'--port',str(port),'--hosts',str(hosts)],env=env,stdout=log,stderr=log)
    endpoint=f'127.0.0.1:{port}';a=b=None
    def expression(operation,tree='spectroscopy'):
        arguments=[operation]+([tree] if tree else [])+['--thin','--server',endpoint,'--directory',str(directory)]
        out=io.StringIO()
        with contextlib.redirect_stdout(out):access.environment_main(arguments)
        return out.getvalue()
    try:
        for _ in range(50):
            if server.poll() is not None:raise ValueError((root/'mdsip.log').read_text())
            try:
                with socket.create_connection(('127.0.0.1',port),timeout=0.2):break
            except OSError:time.sleep(0.1)
        access.probe_isolation(endpoint)
        a=access.Connection(endpoint);b=access.Connection(endpoint)
        assert missing(a) and missing(b)
        activation,deactivation=expression('activate'),expression('deactivate')
        receipt=json.loads(a.get(activation));assert receipt['directory']==str(directory)
        thin_value=read_record(a);assert missing(b)
        assert json.loads(a.get(activation))['directory']==str(directory)
        a.get('TreeOpen("spectroscopy",1000616005,1)')
        try:a.get(deactivation)
        except ValueError:pass
        else:raise ValueError('Deactivation accepted an open tree')
        a.get('TreeClose("spectroscopy",1000616005)');a.get(deactivation)
        assert a.get('getenv("spectroscopy_path")')==str(archive) and missing(a)
        a.close();a=access.Connection(endpoint);assert missing(a)
        for command in ('spectroscopy_path=','spectroscopy_path'):
            a.get('setenv('+access.tdi_string(command)+')')
            a.get('setenv('+access.tdi_string('default_tree_path='+str(archive))+')')
            a.get(activation);assert read_record(a)==thin_value;a.get(deactivation)
            existed=a.get('_old=""; MdsShr->TranslateLogicalXd(descr("spectroscopy_path"),xd(_old))')
            assert bool(existed&1)==('=' in command)
        a.get(expression('activate',None));assert read_record(a)==thin_value
        a.get(expression('deactivate',None));assert a.get('getenv("default_tree_path")')==str(archive)
        routes={}
        launcher=root/'backend'
        import shlex
        launcher.write_text('#!/bin/sh\nexec '+shlex.quote(sys.executable)+' '+shlex.quote(str(Path(__file__).with_name('repair_access.py')))+' "$@"\n');launcher.chmod(0o700)
        frontend=Path(__file__).with_name('activate-repaired-shots.sh')
        for label,remote in [('local',[]),('distributed',['--server',endpoint])]:
            command='. '+shlex.quote(str(frontend))+' spectroscopy --directory '+shlex.quote(str(directory))
            if remote:command+=' --server '+endpoint
            undo='. '+shlex.quote(str(frontend))+' --deactivate spectroscopy --directory '+shlex.quote(str(directory))
            command+='; '+shlex.quote(sys.executable)+' '+shlex.quote(__file__)+' --read; '+undo
            child=subprocess.run(['bash','-c',command],env=dict(env,NCI_REPAIR_ACCESS=str(launcher)),capture_output=True,text=True,check=True)
            value=json.loads(child.stdout)['value'];assert value==thin_value
            routes[label]=dict(value=value,prefix=(endpoint+'::' if remote else '')+str(directory))
        assert {p.name:artifact.sha(p) for p in archive.iterdir()}==original
        assert {p.name:artifact.sha(p) for p in directory.iterdir() if p.is_file()}==prepared_before
        result=dict(fixture=str(root),directory=str(directory),sql_used=False,llm_used=False,
            original_archive_unchanged=True,activation_copied_or_modified_files=False,
            native=json.loads((validation_stage/'native-validation.json').read_text())['summary'],
            thin_value=thin_value,thin_isolation=True,thin_reconnect_reset=True,thin_empty_unset_restore=True,
            thin_default_path_restore=True,thin_open_tree_deactivation_refused=True,routes=routes,
            candidate_sha256=info['nci_sha256'])
        Path(args.out).write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result,indent=2))
    finally:
        if a:a.close()
        if b:b.close()
        server.terminate()
        try:server.wait(timeout=10)
        except subprocess.TimeoutExpired:server.kill();server.wait()
        log.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--read',action='store_true')
    parser.add_argument('--source',default='/tmp/nci-progression-fixture')
    parser.add_argument('--stage',default='/tmp/nci-repair-work-dvxcs2d8/candidate/shots/1000616005/r0001')
    parser.add_argument('--out',default='results/native-persistent-access-verification.json')
    run(parser.parse_args())

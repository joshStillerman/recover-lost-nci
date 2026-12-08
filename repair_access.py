#!/usr/bin/env python3
"""Shot-independent repaired-tree path activation. No copies, SQL or LLM."""
import argparse
import ctypes as C
import hashlib
import json
import os
import re
import shlex
import struct
import sys
import uuid

sys.dont_write_bytecode=True
os.environ['PYTHONDONTWRITEBYTECODE']='1'
from native_validate import Dsc,XD,find_library_dir,verify_abi

DEFAULT_DIRECTORY='/cmod/trees/archives/repaired-shots'


def tdi_string(value):
    return json.dumps(str(value),ensure_ascii=True)


class Connection:
    """Small scalar-only MDSip client using the installed native library."""
    def __init__(self,server,library=None):
        directory=find_library_dir(library);verify_abi(directory)
        suffix='.dylib' if (directory/'libMdsIpShr.dylib').exists() else '.so'
        self.ip=C.CDLL(str(directory/('libMdsIpShr'+suffix)))
        self.mds=C.CDLL(str(directory/('libMdsShr'+suffix)))
        self.ip.ConnectToMds.argtypes=[C.c_char_p];self.ip.ConnectToMds.restype=C.c_int
        self.ip.MdsIpGetDescriptor.argtypes=[C.c_int,C.c_char_p,C.c_int,C.c_void_p,C.POINTER(XD)]
        self.ip.DisconnectFromMds.argtypes=[C.c_int]
        self.mds.MdsFree1Dx.argtypes=[C.POINTER(XD),C.c_void_p]
        self.id=self.ip.ConnectToMds(server.encode())
        if self.id<0:raise ValueError('Cannot connect to MDSip: '+server)

    def get(self,expression):
        out=XD(0,24,192,None,0)
        try:
            status=self.ip.MdsIpGetDescriptor(self.id,expression.encode(),0,None,C.byref(out))
            if not status&1:raise ValueError(f'MDSip expression failed with status {status}; inspect server helper access and connection state')
            if not out.pointer:raise ValueError('MDSip returned no scalar result')
            descriptor=Dsc.from_address(out.pointer)
            if descriptor.cls not in (1,2):raise ValueError('Expected scalar MDSip response')
            raw=C.string_at(descriptor.pointer,descriptor.length)
            if descriptor.dtype==14:return raw.decode()
            if descriptor.dtype in (52,53):return struct.unpack('=f' if descriptor.dtype==52 else '=d',raw)[0]
            if descriptor.dtype in (2,3,4,5,6,7,8,9):return int.from_bytes(raw,sys.byteorder,signed=descriptor.dtype>=6)
            raise ValueError('Unsupported MDSip response datatype')
        finally:self.mds.MdsFree1Dx(C.byref(out),None)

    def close(self):
        if self.id>=0:self.ip.DisconnectFromMds(self.id);self.id=-1


def probe_isolation(server,library=None):
    key='NCI_REPAIR_PROBE_'+uuid.uuid4().hex;value=uuid.uuid4().hex
    a=Connection(server,library);b=None
    try:
        b=Connection(server,library)
        status=a.get('setenv('+tdi_string(key+'='+value)+')')
        if not status&1 or a.get('getenv('+tdi_string(key)+')')!=value or b.get('getenv('+tdi_string(key)+')')!='':
            raise ValueError('MDSip environments are shared; thin activation is refused. Use nci-repair-access serve on the server and an SSH-forwarded repair endpoint instead.')
    finally:
        try:a.get('setenv('+tdi_string(key)+')')
        finally:
            a.close()
            if b:b.close()



def tdi_path_scripts(variable,prepare,token=None):
    token=token or uuid.uuid4().hex;state='_nci_'+token;q=tdi_string
    activation=f'''public fun nci_activate_{token}() {{
  if (if_error(public {state}_active,0)) {{
    if (getenv({q(variable)}) != public {state}_expected) abort();
    return(public {state}_receipt);
  }}
  if (if_error(getdbi("NUMBER_OPENED"),0)>0) abort();
  {prepare}
  _old=""; _existed=MdsShr->TranslateLogicalXd(descr({q(variable)}),xd(_old));
  public {state}_set=_existed & 1;
  public {state}_previous=getenv({q(variable)});
  _fallback=getenv({q(variable)});
  if (len(_fallback)==0) _fallback=getenv("default_tree_path");
  _path=_nci_view;
  if (len(_fallback)>0) _path=_path // ";" // _fallback;
  _status=setenv({q(variable+'=')} // _path);
  if (!(_status & 1)) abort();
  public {state}_expected=_path;
  public {state}_receipt=_nci_receipt;
  public {state}_active=1;
  return(_nci_receipt);
}};
nci_activate_{token}()
'''
    deactivation=f'''public fun nci_deactivate_{token}() {{
  if (!if_error(public {state}_active,0)) abort();
  if (getenv({q(variable)}) != public {state}_expected) abort();
  if (if_error(getdbi("NUMBER_OPENED"),0)>0) abort();
  _command={q(variable)};
  if (public {state}_set) _command=_command // "=" // public {state}_previous;
  _status=setenv(_command);
  if (!(_status & 1)) abort();
  public {state}_active=0;
  return("Repair deactivated; previous server path restored. Cache retained.");
}};
nci_deactivate_{token}()
'''
    return activation,deactivation



def shell_change(operation,variable,prefix):
    state='_nci_repaired_'+variable
    q=shlex.quote
    if operation=='activate':
        body=f'''if [ "${{{state}_active-}}" = 1 ]; then
  if [ "${{{variable}-}}" != "${{{state}_expected}}" ] || [ "${{{state}_prefix}}" != {q(prefix)} ]; then
    printf '%s\\n' 'A repair path is active but its settings changed; deactivate that view first.' >&2
    return 2
  fi
  printf '%s\\n' 'Repaired-shot path is already active.' >&2
  return 0
fi
{state}_set="${{{variable}+x}}"
{state}_previous="${{{variable}-}}"
{state}_fallback="${{{variable}:-${{default_tree_path-}}}}"
export {variable}={q(prefix)}"${{{state}_fallback:+;${{{state}_fallback}}}}"
{state}_prefix={q(prefix)}
{state}_expected="${{{variable}}}"
{state}_active=1
printf '%s\\n' {q('Repaired-shot path active: '+variable+' -> '+prefix+'; consult the per-shot repair caveats.')} >&2
'''
    else:
        body=f'''if [ "${{{state}_active-}}" != 1 ]; then
  printf '%s\\n' {q('No repaired-shot path is active for '+variable+' in this shell.')} >&2
  return 2
fi
if [ "${{{variable}-}}" != "${{{state}_expected}}" ]; then
  printf '%s\\n' 'Tree path changed; settings preserved.' >&2
  return 2
fi
if [ "${{{state}_set}}" = x ]; then
  export {variable}="${{{state}_previous}}"
else
  unset {variable}
fi
unset {state}_set {state}_previous {state}_fallback {state}_prefix {state}_expected {state}_active
printf '%s\\n' {q('Repaired-shot path deactivated: '+variable+' restored.')} >&2
'''
    return '_nci_repaired_path_change() {\n'+body+'}\n_nci_repaired_path_change\n'


def environment_main(argv):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation',choices=['activate','deactivate'])
    parser.add_argument('tree',nargs='?')
    parser.add_argument('--server',help='distributed server or thin target; hostname[:port]')
    parser.add_argument('--thin',action='store_true',help='emit TDI for the existing application connection')
    parser.add_argument('--local',action='store_true',help='force a local directory prefix')
    parser.add_argument('--directory',default=DEFAULT_DIRECTORY)
    args=parser.parse_args(argv)
    if args.tree and not re.fullmatch('[a-z][a-z0-9_]*',args.tree):raise ValueError('Invalid tree name')
    if not args.directory.startswith('/') or any(c in args.directory for c in ('\n','\r',';')):
        raise ValueError('Use one absolute repaired-shot directory')
    if args.server and not re.fullmatch(r'[A-Za-z0-9_.-]+(?::[0-9]+)?',args.server):raise ValueError('Use hostname[:port]')
    variable=args.tree+'_path' if args.tree else 'default_tree_path'
    if args.thin:
        server=args.server or 'mfedata01.psfc.mit.edu:8000'
        probe_isolation(server)
        receipt=json.dumps(dict(directory=args.directory,variable=variable,
            warning='RECONSTRUCTED SHOT VIEW: consult per-shot caveats; original archives remain unchanged.'))
        prepare='_nci_view='+tdi_string(args.directory)+'; _nci_receipt='+tdi_string(receipt)+';'
        token=hashlib.sha256((variable+'|'+args.directory).encode()).hexdigest()[:24]
        activate,deactivate=tdi_path_scripts(variable,prepare,token)
        print(activate if args.operation=='activate' else deactivate,end='')
        return
    server=args.server
    if not server and not args.local:
        effective=os.environ.get(variable) or os.environ.get('default_tree_path','')
        for entry in effective.split(';'):
            match=re.match(r'^([A-Za-z0-9_.-]+(?::[0-9]+)?)::',entry)
            if match:server=match[1];break
    prefix=(server+'::' if server else '')+args.directory
    print(shell_change(args.operation,variable,prefix),end='')


def main():
    if sys.argv[1:2]==['environment']:
        try:environment_main(sys.argv[2:])
        except (OSError,ValueError,RuntimeError) as exc:raise SystemExit(str(exc)) from None
        return
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=['probe','serve'],nargs='?')
    parser.add_argument('--server',default='mfedata01.psfc.mit.edu:8000')
    parser.add_argument('--port',type=int,default=18000)
    parser.add_argument('--lib')
    args=parser.parse_args()
    if args.mode=='serve':
        from repair_mdsip_server import serve
        serve(args.port,library=args.lib)
    elif args.mode=='probe':
        probe_isolation(args.server,args.lib)
        print('MDSip connection environments are isolated.')
    else:parser.print_help()


if __name__=='__main__':main()

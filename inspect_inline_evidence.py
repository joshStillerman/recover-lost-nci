#!/usr/bin/env python3
"""Inspect numeric/scalar descriptor evidence without executing stored expressions."""
import ctypes as C
import json
import os
from pathlib import Path
import re
import struct
import numpy as np
from native_validate import Dsc, XD, Array
from nci_recover import tree_nodes, decode_nci, write_json

LIBDIR = Path('/opt/homebrew/opt/mdsplus/lib')
mds = C.CDLL(str(LIBDIR/'libMdsShr.dylib'))
trees = C.CDLL(str(LIBDIR/'libTreeShr.dylib'))
mds.MdsFree1Dx.argtypes = [C.POINTER(XD), C.c_void_p]
mds.MdsDecompress.argtypes = [C.c_void_p, C.POINTER(XD)]
trees._TreeOpen.argtypes = [C.POINTER(C.c_void_p), C.c_char_p, C.c_int, C.c_int]
trees._TreeGetRecord.argtypes = [C.c_void_p, C.c_int, C.POINTER(XD)]
trees._TreeClose.argtypes = [C.POINTER(C.c_void_p), C.c_char_p, C.c_int]
opcodes = re.findall(r'^OPC\(\s*([^,]+),', Path('/opt/homebrew/opt/mdsplus/include/opcbuiltins.h').read_text(), re.M)
DTYPES = {2:'u1',3:'<u2',4:'<u4',5:'<u8',6:'i1',7:'<i2',8:'<i4',9:'<i8',52:'<f4',53:'<f8'}


def vax_f(raw):
    words=np.frombuffer(raw,dtype='<u2').reshape(-1,2).astype(np.uint32)
    first,last=words[:,0],words[:,1]
    exp=(first>>7)&255
    value=np.ldexp(((1<<23)|((first&127)<<16)|last).astype(np.float64),exp.astype(np.int32)-152)
    value=np.where(first&32768,-value,value)
    return np.where(exp,value,0.)


def numeric(raw,dtype):
    if dtype==10:return vax_f(raw)
    if dtype in DTYPES:return np.frombuffer(raw,dtype=DTYPES[dtype])
    return None


def inspect(stage, shot, out, filter_regions=True):
    stage=Path(stage).resolve()
    nodes=tree_nodes((stage/f'spectroscopy_{shot}.tree').read_bytes())
    nci=(stage/f'spectroscopy_{shot}.characteristics').read_bytes()
    os.environ['spectroscopy_path']=str(stage)
    context=C.c_void_p()
    status=trees._TreeOpen(C.byref(context),b'spectroscopy,""',shot,1)
    if not status&1:raise RuntimeError(('open',status))
    arrays_dir=out/'arrays';arrays_dir.mkdir(parents=True,exist_ok=True)

    def walk(address, node, label='root', depth=0):
        if not address:return None
        if depth>100:raise ValueError('depth')
        d=Dsc.from_address(address)
        obj=dict(dtype=d.dtype,cls=d.cls)
        if d.cls in (1,2):
            raw=C.string_at(d.pointer,d.length)
            if d.dtype in (14,191,193):obj['value']=raw.decode('utf-8',errors='replace')
            elif d.dtype==192:
                nid=struct.unpack('<I',raw)[0];obj.update(nid=nid,path=nodes[nid&0xffffff]['path'] if nid&0xffffff<len(nodes) else '?')
            else:
                nums=numeric(raw,d.dtype)
                obj['value']=nums.tolist() if nums is not None else raw.hex()
            return obj
        if d.cls==195:
            if not d.pointer:return dict(obj,shape_only=True)
            x=XD(0,24,192,None,0)
            try:
                status=mds.MdsDecompress(address,C.byref(x))
                if not status&1:raise RuntimeError(('decompress',status))
                return dict(compressed=True,expanded=walk(x.pointer,node,label,depth+1))
            finally:mds.MdsFree1Dx(C.byref(x),None)
        if d.cls==4:
            a=Array.from_address(address);raw=C.string_at(a.pointer,a.arsize)
            nums=numeric(raw,a.dtype)
            shape=list((C.c_int32*a.dimct).from_address(address+C.sizeof(Array)+8)) if a.flags&0x40 else []
            obj.update(element_bytes=a.length,array_bytes=a.arsize,dimensions=a.dimct,shape=shape)
            if nums is not None:
                filename=f'{node}-{label.replace(".","-")}.npy'
                np.save(arrays_dir/filename,nums)
                obj.update(array_file=str((arrays_dir/filename).resolve()),count=nums.size,
                           first=nums[:8].tolist(),last=nums[-8:].tolist(),
                           minimum=float(np.nanmin(nums)) if nums.size else None,maximum=float(np.nanmax(nums)) if nums.size else None)
            elif a.dtype==14:obj['text']=raw.decode('utf-8',errors='replace')[:1000]
            return obj
        if d.cls==194:
            count=C.c_uint8.from_address(address+C.sizeof(Dsc)).value
            ptrs=(C.c_void_p*count).from_address(address+C.sizeof(Dsc)+8)
            if d.length:
                raw=C.string_at(d.pointer,d.length)
                if d.dtype==199:
                    op=struct.unpack('<H',raw)[0];obj['op']=opcodes[op].strip() if op<len(opcodes) else str(op)
                else:obj['record_value_hex']=raw.hex()
            obj['children']=[walk(p,node,f'{label}.{j}',depth+1) for j,p in enumerate(ptrs)]
            return obj
        return dict(obj,unsupported=True)

    records=[]
    try:
        for node in nodes:
            path=node['path'];nid=node['node'];info=decode_nci(nci[nid*42:(nid+1)*42])
            if not node['linked'] or info['kind']=='empty':continue
            if filter_regions and not any(k in path for k in ('.HIREX','.CHROMEX')):continue
            x=XD(0,24,192,None,0)
            try:
                status=trees._TreeGetRecord(context,nid,C.byref(x))
                if status&1:records.append(dict(node=nid,path=path,record=walk(x.pointer,nid)))
                else:records.append(dict(node=nid,path=path,error=status))
            finally:mds.MdsFree1Dx(C.byref(x),None)
    finally:trees._TreeClose(C.byref(context),b'spectroscopy',shot)
    write_json(out/f'evidence-{shot}.json',records)
    return records


if __name__=='__main__':
    out=Path('results/inline-evidence');out.mkdir(exist_ok=True)
    for shot,stage in [(1000616003,'/tmp/spectroscopy'),(1000616004,'/tmp/spectroscopy'),(1000616005,'results/validated/1000616005-consensus')]:
        target=out/str(shot);target.mkdir(exist_ok=True)
        result=inspect(stage,shot,target)
        print(shot,len(result),'records inspected')

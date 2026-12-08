#!/usr/bin/env python3
"""Open staged trees READ ONLY using installed MDSplus and check every selection.

Serializes each retrieved descriptor and expands compressed arrays through
MdsDecompress. Never evaluates a stored signal, expression, or action.
"""
import argparse
import ctypes as C
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


class Dsc(C.Structure):
    _fields_ = [('length', C.c_uint16), ('dtype', C.c_uint8),
                ('cls', C.c_uint8), ('pointer', C.c_void_p)]


class XD(C.Structure):
    _fields_ = Dsc._fields_ + [('l_length', C.c_uint32)]


class Array(C.Structure):
    _fields_ = Dsc._fields_ + [('scale', C.c_int8), ('digits', C.c_uint8),
                # aflags_t uses unsigned bitfields, sizeof=4, alignment=4 on
                # this installed macOS ABI. It is ONE byte only on disk.
                ('flags', C.c_uint32), ('dimct', C.c_uint8), ('arsize', C.c_uint32)]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def find_library_dir(explicit=None):
    candidates = [Path(explicit)] if explicit else []
    if not explicit:
        if os.environ.get('MDSPLUS_DIR'):
            candidates.append(Path(os.environ['MDSPLUS_DIR'])/'lib')
        executable = shutil.which('mdstcl')
        if executable:
            candidates.append(Path(executable).resolve().parent.parent/'lib')
        candidates += [Path('/opt/homebrew/opt/mdsplus/lib'), Path('/usr/local/mdsplus/lib'),
                       Path('/usr/local/lib'), Path('/usr/lib64'),Path('/usr/lib/x86_64-linux-gnu')]
    for directory in candidates:
        if any((directory/('libMdsShr'+suffix)).exists() and (directory/('libTreeShr'+suffix)).exists()
               for suffix in ('.dylib', '.so')):
            return directory.resolve()
    raise RuntimeError('MDSplus libraries not found; supply --lib DIRECTORY')


def verify_abi(library):
    """Refuse native pointer access unless ctypes matches the installed headers."""
    includes=[library.parent/'include',library.parent/'include'/'mdsplus',Path('/usr/include/mdsplus')]
    include=next((path for path in includes if (path/'mdsdescrip.h').exists()),includes[0])
    compiler = shutil.which('cc')
    if not compiler or not (include/'mdsdescrip.h').exists():
        raise RuntimeError('ABI verification needs cc and the matching MDSplus include directory')
    source = '''#include <stdio.h>
#include <stddef.h>
#include <mdsdescrip.h>
int main(void) {
printf("%zu %zu %zu %zu %zu %zu %zu %zu", sizeof(mdsdsc_t), sizeof(mdsdsc_xd_t),
sizeof(mdsdsc_a_t), offsetof(mdsdsc_a_t,aflags), offsetof(mdsdsc_a_t,dimct),
offsetof(mdsdsc_a_t,arsize), offsetof(mdsdsc_r_t,ndesc), offsetof(mdsdsc_r_t,dscptrs)); }
'''
    with tempfile.TemporaryDirectory(prefix='nci-abi-',dir='/tmp') as temp:
        binary = Path(temp)/'probe'
        built = subprocess.run([compiler, '-I'+str(include), '-x', 'c', '-o', str(binary), '-'],
                               input=source, text=True, capture_output=True, timeout=60)
        if built.returncode:
            raise RuntimeError('Cannot verify installed descriptor ABI: '+built.stderr[-2000:])
        actual = list(map(int, subprocess.check_output([str(binary)], text=True, timeout=10).split()))
    expected = [C.sizeof(Dsc), C.sizeof(XD), C.sizeof(Array), Array.flags.offset,
                Array.dimct.offset, Array.arsize.offset, C.sizeof(Dsc), C.sizeof(Dsc)+8]
    if actual != expected:
        raise RuntimeError(f'Unsupported native descriptor ABI: headers={actual}, ctypes={expected}')
    return actual


def validate(stage, library, selection_manifest=None):
    library = find_library_dir(library)
    abi = verify_abi(library)
    stage = Path(stage).resolve()
    manifest = json.loads(Path(selection_manifest or stage/'manifest.json').read_text())
    stem = next(stage.glob('*.tree')).stem
    tree, shot = stem.rsplit('_', 1)
    os.environ[tree+'_path'] = str(stage)
    suffix = '.dylib' if (library/'libMdsShr.dylib').exists() else '.so'
    lib = C.CDLL(str(library/('libMdsShr'+suffix)))
    trees = C.CDLL(str(library/('libTreeShr'+suffix)))
    lib.MdsFree1Dx.argtypes = [C.POINTER(XD), C.c_void_p]
    lib.MdsSerializeDscOut.argtypes = [C.c_void_p, C.POINTER(XD)]
    lib.MdsDecompress.argtypes = [C.c_void_p, C.POINTER(XD)]
    trees._TreeOpen.argtypes = [C.POINTER(C.c_void_p), C.c_char_p, C.c_int, C.c_int]
    trees._TreeGetRecord.argtypes = [C.c_void_p, C.c_int, C.POINTER(XD)]
    trees._TreeClose.argtypes = [C.POINTER(C.c_void_p), C.c_char_p, C.c_int]
    context = C.c_void_p()
    decompressions = 0

    def ok(status, operation):
        if not status & 1:
            raise RuntimeError(f'{operation}: MDSplus status {status}')

    def xd():
        return XD(0, 24, 192, None, 0)

    def free(descriptor):
        lib.MdsFree1Dx(C.byref(descriptor), None)

    def array_hashes(address, depth=0):
        nonlocal decompressions
        if depth > 128:
            raise RuntimeError('native descriptor recursion limit')
        if not address:
            return []
        dsc = Dsc.from_address(address)
        if dsc.cls == 195 and dsc.pointer:
            expanded = xd()
            try:
                ok(lib.MdsDecompress(address, C.byref(expanded)), 'MdsDecompress')
                decompressions += 1
                if not expanded.pointer or Dsc.from_address(expanded.pointer).cls == 195:
                    raise RuntimeError('decompression did not yield an array')
                return array_hashes(expanded.pointer, depth+1)
            finally:
                free(expanded)
        if dsc.cls == 4:
            a = Array.from_address(address)
            if a.arsize > 1024**3:
                raise RuntimeError('array exceeds 1 GiB validation limit')
            shape_bytes = (4*a.dimct if a.flags & 0x40 else 0) + (8*a.dimct if a.flags & 0x80 else 0)
            shape = C.string_at(address+C.sizeof(Array)+C.sizeof(C.c_void_p), shape_bytes) if shape_bytes else b''
            return [dict(dtype=a.dtype, element_length=a.length, dimensions=a.dimct,
                         shape_hex=shape.hex(), array_bytes=a.arsize,
                         sha256=sha(C.string_at(a.pointer, a.arsize)))]
        if dsc.cls == 194:
            ndesc = C.c_uint8.from_address(address+C.sizeof(Dsc)).value
            ptrs = (C.c_void_p*ndesc).from_address(address+C.sizeof(Dsc)+8)
            return [v for ptr in ptrs for v in array_hashes(ptr, depth+1)]
        if dsc.cls == 196:
            a = Array.from_address(address)
            ptrs = (C.c_void_p*(a.arsize//a.length)).from_address(a.pointer)
            return [v for ptr in ptrs for v in array_hashes(ptr, depth+1)]
        return []

    selected = [r for r in manifest['selections'] if r['selected_head'] is not None
                or r.get('inferred_serialized_sha256')]
    report = dict(stage=str(stage), library=str(library), read_only=True,
                  expression_evaluation=False, verified_abi=abi, records=[], failures=[])
    ok(trees._TreeOpen(C.byref(context), (tree+',""').encode(), int(shot), 1), 'TreeOpen(readonly)')
    try:
        for row in selected:
            record, serialized = xd(), xd()
            try:
                ok(trees._TreeGetRecord(context, row['node'], C.byref(record)), 'TreeGetRecord')
                ok(lib.MdsSerializeDscOut(record.pointer, C.byref(serialized)), 'MdsSerializeDscOut')
                array = Array.from_address(serialized.pointer)
                payload = C.string_at(array.pointer, array.arsize)
                if row.get('inferred_serialized_sha256') and sha(payload) != row['inferred_serialized_sha256']:
                    raise RuntimeError('native inline value differs from donor consensus')
                report['records'].append(dict(node=row['node'], path=row['path'],
                    serialized_sha256=sha(payload), arrays=array_hashes(record.pointer)))
            except Exception as exc:
                report['failures'].append(dict(node=row['node'], error=str(exc)))
            finally:
                free(serialized)
                free(record)
    finally:
        trees._TreeClose(C.byref(context), tree.encode(), int(shot))
    report['summary'] = dict(selected=len(selected), retrieved=len(report['records']),
        arrays_checked=sum(len(r['arrays']) for r in report['records']),
        compressed_arrays_expanded=decompressions, failures=len(report['failures']))
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--stage', required=True)
    p.add_argument('--manifest', help='selection manifest, if stage contains the original triplet')
    p.add_argument('--lib', help='MDSplus lib directory; detected when omitted')
    args = p.parse_args()
    report = validate(args.stage, args.lib, args.manifest)
    (Path(args.stage)/'native-validation.json').write_text(json.dumps(report, indent=2)+'\n')
    print(json.dumps(report['summary'], indent=2))
    if report['failures']:
        print(json.dumps(report['failures'][:10], indent=2))
        raise SystemExit(1)


if __name__ == '__main__':
    main()

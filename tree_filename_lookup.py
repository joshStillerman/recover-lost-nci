"""Read-only TreeShr TreeFileName lookup, using MDSplus's actual tree paths."""
import ctypes as C
import json
import os
from pathlib import Path

from native_validate import Dsc, XD, find_library_dir, verify_abi


class FilenameIndex:
    """Resolve individual shot numbers; never enumerate an archive's directories.

    Adjacent searches are bounded. A successful TreeFileName call checks only
    the tree file; the caller must qualify its companions and contents too.
    """
    def __init__(self,tree,source,library=None,tree_path=None,search_limit=1000):
        directory=find_library_dir(library)
        verify_abi(directory)
        suffix='.dylib' if (directory/'libTreeShr.dylib').exists() else '.so'
        self.mds=C.CDLL(str(directory/('libMdsShr'+suffix)))
        self.trees=C.CDLL(str(directory/('libTreeShr'+suffix)))
        self.trees.TreeFileName.argtypes=[C.c_char_p,C.c_int,C.POINTER(XD)]
        self.mds.MdsFree1Dx.argtypes=[C.POINTER(XD),C.c_void_p]
        self.tree=tree
        self.variable=tree+'_path'
        self.old_path=os.environ.get(self.variable)
        self.path=tree_path if tree_path is not None else (os.environ.get(self.variable) or os.environ.get('default_tree_path') or str(Path(source).resolve()))
        self.path=';'.join(part for part in self.path.split(';') if not (
            '/mds-repair-' in part or os.path.lexists(Path(part)/'.nci-repair-views.json') or
            os.path.lexists(Path(part)/'.nci-repaired-directory.json')))
        if not self.path:raise ValueError('No original archive path remains after excluding repaired views')
        os.environ[self.variable]=self.path
        self.search_limit=search_limit
        self.cache={}
        self.trace=[]

    def close(self):
        if self.old_path is None:
            os.environ.pop(self.variable,None)
        else:
            os.environ[self.variable]=self.old_path

    def start_trace(self):
        self.trace=[]

    def get(self,shot,default=None):
        cached=shot in self.cache
        if not cached:
            descriptor=XD(0,24,192,None,0)
            try:
                status=self.trees.TreeFileName(self.tree.encode(),int(shot),C.byref(descriptor))
                name=None
                if status&1 and descriptor.pointer:
                    text=Dsc.from_address(descriptor.pointer)
                    if text.dtype!=14 or text.cls not in (1,2):
                        raise ValueError('TreeFileName did not return a text descriptor')
                    name=os.fsdecode(C.string_at(text.pointer,text.length))
            finally:
                self.mds.MdsFree1Dx(C.byref(descriptor),None)
            info=dict(shot=shot,entrypoint='TreeFileName',status=status,filename=name)
            files={}
            if name:
                if '::' in name:
                    raise ValueError('TreeFileName resolved a remote path. Run recovery where these files are locally accessible: '+name)
                path=Path(name).resolve()
                if path.suffix.lower()!='.tree':
                    raise ValueError('unsupported TreeFileName result: '+name)
                marker=path.parent/'manifest.json'
                managed=False
                if marker.is_file():
                    try:
                        managed=bool(json.loads(marker.read_text()).get('repair_id'))
                    except (ValueError,OSError,AttributeError):
                        pass
                if any(part.startswith('mds-repair-') for part in path.parts) or os.path.lexists(path.parent/'.nci-repair-views.json') or os.path.lexists(path.parent/'.nci-repaired-directory.json') or managed:
                    info['reason']='managed repair view or candidate directory; not an intact archive donor'
                else:
                    for ext in ('tree','datafile','characteristics'):
                        companion=path.with_suffix('.'+ext)
                        if companion.is_file():
                            files[ext]=str(companion)
                    info['reason']='complete_triplet' if len(files)==3 else 'missing_companions'
                    info['missing']=[ext for ext in ('tree','datafile','characteristics') if ext not in files]
            else:
                info['reason']='tree_not_found'
            self.cache[shot]=(files,info)
        files,info=self.cache[shot]
        self.trace.append(dict(info,cache_hit=cached))
        return [dict(files)] if files else default

    def __getitem__(self,shot):
        value=self.get(shot)
        if value is None:
            raise KeyError(shot)
        return value

    def candidate_shots(self,target,side,distance):
        limit=self.search_limit if distance is None else distance
        direction=-1 if side=='before' else 1
        for gap in range(1,limit+1):
            shot=target+direction*gap
            if not 0<shot<2**31:
                break
            entries=self.get(shot,[])
            if len(entries)==1 and set(entries[0])=={'tree','datafile','characteristics'}:
                yield shot

import ctypes as C
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock,patch

from native_validate import Dsc
from tree_filename_lookup import FilenameIndex


class FilenameLookupTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='nci-filename-test-')
        self.root=Path(self.temp.name)
        self.keep=[]
        self.calls=[]
        self.mds,self.trees=MagicMock(),MagicMock()
        self.available={}

        def filename(tree,shot,out):
            self.calls.append(shot)
            if shot not in self.available:
                return 0
            raw=os.fsencode(self.available[shot]);buf=C.create_string_buffer(raw)
            descriptor=Dsc(len(raw),14,1,C.cast(buf,C.c_void_p).value)
            self.keep.extend([buf,descriptor])
            out._obj.pointer=C.addressof(descriptor)
            return 1

        self.trees.TreeFileName.side_effect=filename
        self.patches=[patch('tree_filename_lookup.find_library_dir',return_value=self.root),
            patch('tree_filename_lookup.verify_abi'),
            patch('tree_filename_lookup.C.CDLL',side_effect=[self.mds,self.trees])]
        for item in self.patches:item.start()
        self.environment=patch.dict(os.environ,{'t_path':'/old/path'})
        self.environment.start()
        self.index=FilenameIndex('t',self.root,tree_path='/configured/search;list',search_limit=4)

    def tearDown(self):
        self.index.close()
        self.environment.stop()
        for item in reversed(self.patches):item.stop()
        self.temp.cleanup()

    def add_shot(self,shot,extensions=('tree','datafile','characteristics')):
        stem=self.root/f't_{shot}'
        for ext in extensions:Path(str(stem)+'.'+ext).write_bytes(b'placeholder')
        self.available[shot]=str(stem)+'.tree'

    def test_uses_entrypoint_and_checks_companions_before_accepting(self):
        self.add_shot(102,('tree',))
        self.add_shot(103)
        self.assertEqual(list(self.index.candidate_shots(100,'after',3)),[103])
        self.assertEqual(self.calls,[101,102,103])
        reasons={row['shot']:row['reason'] for row in self.index.trace}
        self.assertEqual(reasons[101],'tree_not_found')
        self.assertEqual(reasons[102],'missing_companions')
        self.assertEqual(reasons[103],'complete_triplet')
        self.assertIn('characteristics',self.index[103][0])

    def test_search_is_bounded_and_cache_is_audited(self):
        self.assertEqual(list(self.index.candidate_shots(100,'before',2)),[])
        self.assertEqual(self.calls,[99,98])
        self.index.get(99)
        self.assertEqual(self.calls,[99,98])
        self.assertTrue(self.index.trace[-1]['cache_hit'])
        self.assertTrue(self.mds.MdsFree1Dx.called)

    def test_preserves_environment_and_rejects_managed_repairs(self):
        self.add_shot(100)
        (self.root/'manifest.json').write_text('{"repair_id":"t-100-r1"}')
        self.assertEqual(self.index.get(100,[]),[])
        self.assertIn('managed repair',self.index.trace[-1]['reason'])
        self.index.close()
        self.assertEqual(os.environ['t_path'],'/old/path')

    def test_username_cache_is_not_an_intact_donor(self):
        self.add_shot(100)
        (self.root/'.nci-repair-views.json').write_text('{"format":"nci-repair-cache-v2","views":{}}')
        self.assertEqual(self.index.get(100,[]),[])
        self.assertIn('managed repair',self.index.trace[-1]['reason'])

    def test_persistent_repaired_directory_is_not_an_intact_donor(self):
        self.add_shot(100)
        (self.root/'.nci-repaired-directory.json').write_text('{"format":"nci-prepared-directory-v2"}')
        self.assertEqual(self.index.get(100,[]),[])
        self.assertIn('managed repair',self.index.trace[-1]['reason'])


if __name__=='__main__':unittest.main()

import contextlib
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import nci_repair
import prepared_triplet as prepared
import repair_artifact as legacy
import repair_access as access


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='nci persistent tests ')
        self.root=Path(self.temp.name);self.archive=self.root/'original';self.archive.mkdir()
        self.tree=self.archive/'t_5.tree';self.tree.write_bytes(b'tree')
        self.tree.with_suffix('.datafile').write_bytes(b'data')
        self.output=self.root/'repaired-shots'
        self.stage=self.root/'stage';self.stage.mkdir()
        self.candidate=self.stage/'t_5.characteristics';self.candidate.write_bytes(b'nci'*14)
        self.report=dict(tree='t',shot=5,nci_sha256=legacy.sha(self.candidate),counts={},
            source_hashes_verified_unchanged=True,native_validation=dict(failures=0,selected=1,retrieved=1),
            source_files={ext:str(self.tree.with_suffix('.'+ext)) for ext in ('tree','datafile')},
            source_hashes={str(self.tree.with_suffix('.'+ext)):legacy.sha(self.tree.with_suffix('.'+ext)) for ext in ('tree','datafile')})
        self.config=dict(repair_directory=str(self.output))

    def tearDown(self):
        self.archive.chmod(0o700)
        self.temp.cleanup()

    def snapshot(self):
        return {p.name:legacy.sha(p) for p in self.archive.iterdir() if p.is_file()}

    def begin(self):
        with prepared.publication_lock(self.tree,self.output):
            return prepared.begin(self.tree,self.candidate,self.report,'Caveats',self.output,0)

    def test_complete_triplet_only_in_repaired_directory(self):
        original=self.snapshot();self.archive.chmod(0o555)
        info=self.begin()
        self.assertFalse((self.output/'t_5.tree').exists())
        prepared.finish(self.tree,self.output,info,123)
        self.assertEqual(self.snapshot(),original)
        self.assertEqual((self.output/'t_5.tree').read_bytes(),b'tree')
        self.assertEqual((self.output/'t_5.datafile').read_bytes(),b'data')
        self.assertEqual((self.output/'t_5.characteristics').read_bytes(),self.candidate.read_bytes())
        self.assertEqual(prepared.load(self.tree,self.output)['dbkey'],123)
        self.assertFalse(self.tree.with_suffix('.characteristics').exists())

    def test_sql_failure_and_retry_preserve_guid_without_original_writes(self):
        before=self.snapshot()
        with patch.object(nci_repair,'connect'),patch.object(nci_repair,'post',side_effect=RuntimeError('SQL unavailable')):
            with self.assertRaisesRegex(RuntimeError,'SQL unavailable'):
                nci_repair.publish(self.tree,self.config,'example',self.stage,self.report,'Caveats',0)
        info=prepared.load(self.tree,self.output,committed=False)
        self.assertFalse((self.output/'t_5.tree').exists())
        with patch.object(nci_repair,'connect'),patch.object(nci_repair,'post',return_value=123) as post,contextlib.redirect_stdout(io.StringIO()):
            result=nci_repair.publish(self.tree,self.config,'example')
        self.assertEqual(result['guid'],info['guid'])
        self.assertEqual(post.call_args.args[-1],info['guid'])
        self.assertEqual(self.snapshot(),before)
        with patch.object(nci_repair,'connect') as db,patch.object(nci_repair,'password_for') as password,contextlib.redirect_stdout(io.StringIO()):
            nci_repair.publish(self.tree,self.config,None)
            db.assert_not_called();password.assert_not_called()

    def test_existing_intact_source_or_conflicting_destination_refused(self):
        standard=self.tree.with_suffix('.characteristics');standard.write_bytes(b'intact')
        with self.assertRaises(ValueError):self.begin()
        self.assertFalse(self.output.exists());self.assertEqual(standard.read_bytes(),b'intact')
        standard.unlink();self.output.mkdir();(self.output/'t_5.characteristics').write_bytes(b'prior')
        with self.assertRaisesRegex(ValueError,'already exist'):self.begin()
        self.assertEqual((self.output/'t_5.characteristics').read_bytes(),b'prior')

    def test_tampered_source_cannot_publish(self):
        info=self.begin();self.tree.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'Original source changed'):prepared.finish(self.tree,self.output,info,123)
        self.assertFalse((self.output/'t_5.tree').exists())

    def test_changed_source_cannot_be_treated_as_a_new_validated_snapshot(self):
        self.tree.write_bytes(b'changed after validation')
        with self.assertRaisesRegex(ValueError,'since native validation'):self.begin()
        self.assertFalse((self.output/'t_5.repair.json').exists())

    def test_legacy_repair_is_imported_readonly_with_a_new_logbook_receipt(self):
        info=legacy.begin(self.tree,self.stage,self.report,'Existing caveats','/tmp/old-access-helper')
        old=legacy.finish(self.tree,info,321)
        before=self.snapshot();self.archive.chmod(0o555)
        with patch.object(nci_repair,'connect') as db,patch.object(nci_repair,'password_for',return_value='example') as password,patch.object(nci_repair,'post',return_value=322) as post,patch.object(nci_repair,'run_batch') as batch,contextlib.redirect_stdout(io.StringIO()):
            result=nci_repair.publish(self.tree,self.config,None)
        db.assert_called_once_with({},'example',readonly=False);password.assert_called_once();batch.assert_not_called()
        self.assertEqual(result['dbkey'],322);self.assertTrue(result['legacy_import'])
        self.assertNotEqual(result['guid'],old['guid'])
        self.assertEqual(result['previous_logbook_entry'],dict(dbkey=321,guid=old['guid']))
        self.assertEqual(post.call_args.kwargs,dict(tree='t',previous=result['previous_logbook_entry']))
        self.assertEqual(post.call_args.args[-1],result['guid'])
        self.assertIn('Existing caveats',result['logbook_text'])
        self.assertIn('Prepared triplet: '+str(self.output.resolve()),result['logbook_text'])
        self.assertIn('Supersedes logbook DBKEY 321',result['logbook_text'])
        self.assertNotIn('Candidate: '+str(legacy.names(self.tree)['candidate']),result['logbook_text'])
        self.assertEqual(self.snapshot(),before)
        self.assertEqual((self.output/'t_5.characteristics').read_bytes(),self.candidate.read_bytes())

    def test_legacy_publication_failure_keeps_the_new_guid_and_previous_receipt_for_retry(self):
        old=legacy.begin(self.tree,self.stage,self.report,'Existing caveats','/tmp/old-access-helper')
        legacy.finish(self.tree,old,321)
        before=self.snapshot()
        with patch.object(nci_repair,'connect'),patch.object(nci_repair,'post',side_effect=RuntimeError('SQL unavailable')):
            with self.assertRaisesRegex(RuntimeError,'SQL unavailable'):
                nci_repair.publish(self.tree,self.config,'example')
        pending=prepared.load(self.tree,self.output,committed=False)
        self.assertIsNone(pending['dbkey'])
        self.assertNotEqual(pending['guid'],old['guid'])
        self.assertFalse((self.output/'t_5.tree').exists())
        with patch.object(nci_repair,'connect'),patch.object(nci_repair,'post',return_value=322) as post,contextlib.redirect_stdout(io.StringIO()):
            result=nci_repair.publish(self.tree,self.config,'example')
        self.assertEqual(result['guid'],pending['guid'])
        self.assertEqual(post.call_args.kwargs['previous'],dict(dbkey=321,guid=old['guid']))
        self.assertEqual(self.snapshot(),before)

    def test_multiple_trees_and_shots_share_one_directory(self):
        one=self.begin();prepared.finish(self.tree,self.output,one,123)
        for tree,shot in [('t',6),('u',7)]:
            source=self.archive/f'{tree}_{shot}.tree';source.write_bytes(b'tree')
            source.with_suffix('.datafile').write_bytes(b'data')
            report=dict(self.report,tree=tree,shot=shot)
            with prepared.publication_lock(source,self.output):
                info=prepared.begin(source,self.candidate,report,'Caveats',self.output,0)
                prepared.finish(source,self.output,info,shot)
        for name in ('t_5','t_6','u_7'):
            for ext in ('tree','datafile','characteristics'):self.assertTrue((self.output/(name+'.'+ext)).is_file())

    def test_public_read_bits_do_not_require_chgrp_but_restricted_bits_do(self):
        self.output.mkdir()
        with patch.object(prepared.os,'chown',side_effect=PermissionError('not a member')):
            target=self.output/'readable'
            prepared.copy_verified(self.tree,target,legacy.sha(self.tree),0o444,self.tree.stat().st_gid+10000)
            self.assertEqual(target.read_bytes(),b'tree')
            self.assertEqual(target.stat().st_mode&0o777,0o444)
            with self.assertRaises(PermissionError):
                prepared.copy_verified(self.tree,self.output/'restricted',legacy.sha(self.tree),0o440,self.tree.stat().st_gid+10000)
        self.assertFalse((self.output/'restricted').exists())


class ActivationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='nci shared activation ')
        self.root=Path(self.temp.name)
        self.prefix=str(self.root/'repaired-shots')
        self.frontend=Path(__file__).with_name('activate-repaired-shots.sh').resolve()
        self.launcher=self.root/'backend'
        program='import sys; import repair_access as a; a.environment_main(sys.argv[2:])'
        self.launcher.write_text('#!/bin/sh\nexec '+shlex.quote(sys.executable)+' -c '+shlex.quote(program)+' "$@"\n')
        self.launcher.chmod(0o700)
        self.env=dict(os.environ,NCI_REPAIR_ACCESS=str(self.launcher),PYTHONPATH=str(self.frontend.parent))

    def tearDown(self):self.temp.cleanup()

    def run_shell(self,script,env=None,shell='bash'):
        return subprocess.run([shell,'-c',script],env=dict(self.env,**(env or {})),text=True,capture_output=True,check=True)

    def command(self,arguments=''):
        return '. '+shlex.quote(str(self.frontend))+' '+arguments+' --directory '+shlex.quote(self.prefix)

    def test_named_and_default_unset_empty_set_roundtrips(self):
        for shell in ('bash','zsh'):
            if not shutil.which(shell):continue
            for tree,variable in [('t','t_path'),('','default_tree_path')]:
                for prior in (None,'','archive'):
                    env=dict(self.env,default_tree_path='fallback')
                    env.pop(variable,None)
                    if prior is not None:env[variable]=prior
                    command=self.command(tree)
                    undo=self.command('--deactivate '+tree)
                    script=command+'; printf "%s\\n" "$'+variable+'"; '+undo+'; printf "%s\\n" "${'+variable+'+x}" "${'+variable+'-}"'
                    result=subprocess.run([shell,'-c',script],env=env,text=True,capture_output=True,check=True)
                    expected_fallback=(prior or ('fallback' if tree else ''))
                    self.assertEqual(result.stdout.splitlines(),[self.prefix+(';' + expected_fallback if expected_fallback else ''),'x' if prior is not None else '',prior or ''])
        # Activation never creates the data directory or copies a triplet.
        self.assertFalse(Path(self.prefix).exists())

    def test_changed_and_inactive_state_stop_without_false_success(self):
        for initial in ('',self.command('t')+'; t_path=changed; '):
            result=self.run_shell(initial+self.command('--deactivate t')+'; nci_test_status=$?; printf "%s\\n" "$nci_test_status" "$t_path"',dict(t_path='original'))
            self.assertEqual(result.stdout.splitlines(),['2','changed' if initial else 'original'])
            self.assertNotIn('path deactivated:',result.stderr)
            self.assertNotIn('can only',result.stderr)

    def test_direct_execution_gives_source_instruction_and_stops(self):
        for arguments in ([],['--deactivate'],['--deactivate','t']):
            result=subprocess.run([str(self.frontend)]+arguments,env=self.env,text=True,capture_output=True)
            self.assertEqual(result.returncode,2);self.assertIn('source ',result.stderr)
            self.assertNotIn('can only',result.stderr);self.assertNotIn('path deactivated:',result.stderr)

    def test_distributed_prefix_is_inferred_and_restored(self):
        result=self.run_shell(self.command('t')+'; printf "%s\\n" "$t_path"; '+self.command('--deactivate t')+'; printf "%s\\n" "$t_path"',dict(t_path='mfedata01:8000::/archive'))
        self.assertEqual(result.stdout.splitlines(),['mfedata01:8000::'+self.prefix+';mfedata01:8000::/archive','mfedata01:8000::/archive'])

    def test_explicit_tree_and_default_scopes_are_independent(self):
        script=self.command('t')+'; '+self.command('')+'; '+self.command('--deactivate t')+'; printf "%s\\n" "$t_path" "$default_tree_path"; '+self.command('--deactivate')
        result=self.run_shell(script,dict(t_path='tree-original',default_tree_path='default-original'))
        self.assertEqual(result.stdout.splitlines(),['tree-original',self.prefix+';default-original'])


if __name__=='__main__':unittest.main()

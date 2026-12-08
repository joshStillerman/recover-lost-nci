import argparse
import contextlib
import csv
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import nci_repair


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='nci command test ')
        self.root=Path(self.temp.name);self.archive=self.root/'archive';self.archive.mkdir()
        self.files={ext:str(self.archive/('t_5.'+ext)) for ext in ('tree','datafile')}
        for filename in self.files.values():Path(filename).write_bytes(b'original')

    def tearDown(self):self.temp.cleanup()

    def test_eligibility_requires_exact_missing_nci_case(self):
        nci_repair.eligible(self.files)
        for ext in ('tree','datafile'):
            files=dict(self.files);del files[ext]
            with self.assertRaises(ValueError):nci_repair.eligible(files)
        nci=self.archive/'t_5.characteristics';nci.write_bytes(b'')
        with self.assertRaises(ValueError):nci_repair.eligible(self.files)
        nci.unlink();nci.symlink_to(self.root/'absent')
        with self.assertRaises(ValueError):nci_repair.eligible(self.files)

    def options(self):
        return argparse.Namespace(config=str(self.root/'absent-config.json'),lib=None,source=str(self.archive),
            tree='t',shot=5,tree_path=None,run=None,snapshot=str(self.root/'snapshot.json'),
            model=None,node_rules=None,no_llm=True,dry_run=True)

    def index(self):
        files=self.files
        class Index:
            path=str(self.archive)
            def __init__(self,*args):pass
            def get(self,*args):return [files]
            def close(self):pass
        return Index

    def test_refusal_happens_before_database_password_or_output(self):
        (self.archive/'t_5.characteristics').write_bytes(b'intact')
        with patch.object(nci_repair,'FilenameIndex',self.index()),patch.object(nci_repair,'password_for') as password,patch.object(nci_repair.tempfile,'mkdtemp') as temp:
            with self.assertRaises(ValueError):nci_repair.run(self.options())
            password.assert_not_called();temp.assert_not_called()

    def test_dry_run_cannot_post_prepare_or_write_archive(self):
        snapshot=self.root/'snapshot.json';snapshot.write_text('{}')
        work=self.root/'work';work.mkdir()
        def reconstruct(options):
            out=Path(options.out);stage=out/'shots'/'5'/'r0001';stage.mkdir(parents=True)
            for ext in ('tree','datafile','characteristics'):(stage/('t_5.'+ext)).write_bytes(b'candidate')
            report=dict(status='proposed',stage=str(stage),source_hashes={},logbook_text='Proposed logbook body')
            (out/'summary.json').write_text(json.dumps([report]));return 0
        with patch.object(nci_repair,'FilenameIndex',self.index()),patch.object(nci_repair.tempfile,'mkdtemp',return_value=str(work)),patch.object(nci_repair,'run_batch',side_effect=reconstruct),patch.object(nci_repair,'post') as post,patch.object(nci_repair,'publish') as publish,patch.object(nci_repair,'connect') as connect,patch.object(nci_repair,'copy_audit') as audit,contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(nci_repair.run(self.options()),0)
            for action in [post,publish,connect,audit]:action.assert_not_called()
        stage=work/'candidate'/'shots'/'5'/'r0001'
        self.assertEqual(len(list(stage.glob('t_5.*'))),3)
        self.assertIn('DRY RUN',(stage/'logbook-entry.txt').read_text())
        self.assertIn('NO LOGBOOK ENTRY WAS INSERTED OR VOIDED',(stage/'logbook-entry.txt').read_text())
        self.assertFalse(json.loads((work/'result.json').read_text())['logbook_voided'])
        self.assertFalse((self.archive/'t_5.characteristics').exists())
        for filename in self.files.values():self.assertEqual(Path(filename).read_bytes(),b'original')

    def test_normal_run_publishes_then_releases_only_opt_in_commands(self):
        options=self.options();options.dry_run=False
        Path(options.snapshot).write_text('{}')
        config=self.root/'config.json';config.write_text(json.dumps(dict(history_root=str(self.root/'history'),repair_directory=str(self.root/'prepared'))))
        options.config=str(config)
        work=self.root/'work';work.mkdir()
        def reconstruct(arguments):
            out=Path(arguments.out);stage=out/'shots'/'5'/'r0001';stage.mkdir(parents=True)
            for ext in ('tree','datafile','characteristics'):(stage/('t_5.'+ext)).write_bytes(b'candidate')
            report=dict(tree='t',shot=5,status='proposed',stage=str(stage),source_hashes={p:nci_repair.file_hash(p) for p in self.files.values()},source_files=self.files,logbook_text='Caveats',repair_id='t-5-r1',
                nci_sha256=nci_repair.file_hash(stage/'t_5.characteristics'),source_hashes_verified_unchanged=True,
                native_validation=dict(failures=0,retrieved=1,selected=1))
            (out/'summary.json').write_text(json.dumps([report]));return 0
        with patch.object(nci_repair,'FilenameIndex',self.index()),patch.object(nci_repair.tempfile,'mkdtemp',return_value=str(work)),patch.object(nci_repair,'run_batch',side_effect=reconstruct),patch.object(nci_repair,'password_for',return_value='test-secret'),patch.object(nci_repair,'connect'),patch.object(nci_repair,'post',return_value=321) as post,contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(nci_repair.run(options),0)
        self.assertIn('source ',output.getvalue())
        self.assertIn('DBKEY 321',output.getvalue())
        self.assertNotIn('test-secret',output.getvalue())
        self.assertEqual(post.call_args.args[2],5)
        self.assertEqual(post.call_args.kwargs,dict(tree='t',previous=None))
        self.assertIn('explicit path activation',post.call_args.args[3])
        submission=json.loads(next((self.root/'history').glob('*/submission.json')).read_text())
        self.assertEqual(submission['dbkey'],321)
        self.assertEqual(submission['status'],'published')
        self.assertFalse((self.archive/'t_5.characteristics').exists())
        self.assertEqual((self.root/'prepared'/'t_5.characteristics').read_bytes(),b'candidate')
        self.assertEqual(sorted(p.name for p in self.archive.iterdir()),['t_5.datafile','t_5.tree'])
        # Repeating a committed publication does not reconstruct, prompt, or post again.
        with patch.object(nci_repair,'FilenameIndex',self.index()),patch.object(nci_repair,'run_batch') as batch,patch.object(nci_repair,'password_for') as password,patch.object(nci_repair,'post') as again,contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(nci_repair.run(options),0)
            batch.assert_not_called();password.assert_not_called();again.assert_not_called()

    def test_check_target_never_reads_sql_or_creates_output(self):
        options=self.options();options.check_target=True
        with patch.object(nci_repair,'FilenameIndex',self.index()), \
             patch.object(nci_repair,'password_for') as password, \
             patch.object(nci_repair,'run_batch') as batch, \
             patch.object(nci_repair.tempfile,'mkdtemp') as output, \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(nci_repair.run(options),0)
            password.assert_not_called();batch.assert_not_called();output.assert_not_called()
        (self.archive/'t_5.characteristics').write_bytes(b'intact')
        with patch.object(nci_repair,'FilenameIndex',self.index()):
            with self.assertRaisesRegex(ValueError,'already has a characteristics'):
                nci_repair.run(options)

    def test_fresh_refuses_existing_repaired_files_before_work(self):
        options=self.options();options.dry_run=False;options.fresh=True
        options.repair_directory=str(self.root/'prepared')
        destination=Path(options.repair_directory);destination.mkdir()
        old=destination/'t_5.repair.json';old.write_text('preserve this manifest')
        with patch.object(nci_repair,'FilenameIndex',self.index()), \
             patch.object(nci_repair.tempfile,'mkdtemp') as work, \
             patch.object(nci_repair,'password_for') as password:
            with self.assertRaisesRegex(ValueError,'five existing repaired files'):
                nci_repair.run(options)
            work.assert_not_called();password.assert_not_called()
        self.assertEqual(old.read_text(),'preserve this manifest')

    def test_fresh_reconstructs_even_if_a_legacy_candidate_exists(self):
        options=self.options();options.dry_run=False;options.fresh=True
        Path(options.snapshot).write_text('{}')
        config=self.root/'config.json'
        destination=self.root/'prepared'
        config.write_text(json.dumps(dict(history_root=str(self.root/'history'),repair_directory=str(destination))))
        options.config=str(config)
        old=nci_repair.repair_artifact.names(self.files['tree'])
        old['manifest'].write_text('deliberately unreadable legacy metadata')
        old['candidate'].write_bytes(b'old candidate must not be reused')
        work=self.root/'work';work.mkdir()
        def reconstruct(arguments):
            out=Path(arguments.out);stage=out/'shots'/'5'/'r0001';stage.mkdir(parents=True)
            for ext in ('tree','datafile','characteristics'):(stage/('t_5.'+ext)).write_bytes(b'fresh candidate')
            report=dict(tree='t',shot=5,status='proposed',stage=str(stage),
                source_hashes={p:nci_repair.file_hash(p) for p in self.files.values()},source_files=self.files,
                logbook_text='Fresh caveats',repair_id='fresh',nci_sha256=nci_repair.file_hash(stage/'t_5.characteristics'),
                source_hashes_verified_unchanged=True,native_validation=dict(failures=0,retrieved=1,selected=1))
            (out/'summary.json').write_text(json.dumps([report]));return 0
        with patch.object(nci_repair,'FilenameIndex',self.index()), \
             patch.object(nci_repair.tempfile,'mkdtemp',return_value=str(work)), \
             patch.object(nci_repair,'run_batch',side_effect=reconstruct) as batch, \
             patch.object(nci_repair.repair_artifact,'load') as load_legacy, \
             patch.object(nci_repair,'password_for',return_value='test-secret'), \
             patch.object(nci_repair,'connect'),patch.object(nci_repair,'post',return_value=321), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(nci_repair.run(options),0)
            batch.assert_called_once();load_legacy.assert_not_called()
        self.assertEqual((destination/'t_5.characteristics').read_bytes(),b'fresh candidate')
        self.assertEqual(old['candidate'].read_bytes(),b'old candidate must not be reused')
        self.assertEqual(old['manifest'].read_text(),'deliberately unreadable legacy metadata')
        self.assertFalse((self.archive/'t_5.characteristics').exists())

    def test_fresh_publication_cannot_reuse_a_prepared_manifest(self):
        directory=self.root/'prepared';directory.mkdir()
        manifest=directory/'t_5.repair.json';manifest.write_text('old manifest must not be loaded')
        with patch.object(nci_repair.prepared_triplet,'load') as load:
            with self.assertRaisesRegex(ValueError,'empty destination'):
                nci_repair.publish(self.files['tree'],{},None,directory=directory,fresh=True)
            load.assert_not_called()
        self.assertEqual(manifest.read_text(),'old manifest must not be loaded')


class RebuildLoopTests(unittest.TestCase):
    def exercise(self,mode):
        with tempfile.TemporaryDirectory(prefix='nci loop test ') as temporary:
            root=Path(temporary);directory=root/'repaired';directory.mkdir()
            suffixes=('tree','datafile','characteristics','repair.json','repair-logbook.txt')
            shots=() if mode=='empty' else (5,6)
            for shot in shots:
                for suffix in suffixes:(directory/f'spectroscopy_{shot}.{suffix}').write_text('old')
                (directory/f'spectroscopy_{shot}.repair.lock').write_text('keep lock')
            unrelated=directory/'other_5.tree';unrelated.write_text('keep other tree')
            log=root/'calls.jsonl'
            worker=root/'worker.py'
            worker.write_text('''import json,sys
from pathlib import Path
directory=Path(%r); log=Path(%r); mode=%r
arguments=sys.argv[1:]
with log.open('a') as stream: stream.write(json.dumps(arguments)+'\\n')
if arguments==['--help']:
    print('--fresh --check-target' if mode!='old_version' else 'old version');sys.exit(0)
print('worker stdout: '+json.dumps(arguments))
print('worker stderr: '+json.dumps(arguments),file=sys.stderr)
shot=arguments[1]
files=[directory/('spectroscopy_'+shot+'.'+suffix) for suffix in %r]
if '--check-target' in arguments:
    assert all(path.read_text()=='old' for path in files)
    sys.exit(3 if mode=='ineligible' or (mode=='first_ineligible' and shot=='5') else 0)
assert '--fresh' in arguments and '--model' in arguments
assert arguments[arguments.index('--model')+1]=='qwen3:32b'
assert not any(path.exists() for path in files)
if mode=='repair_failure' and shot=='5':sys.exit(7)
for path in files:path.write_text('new')
''' % (str(directory),str(log),mode,suffixes))
            launcher=root/'nci-repair';launcher.write_text('#!/bin/sh\nexec '+shlex.quote(sys.executable)+' '+shlex.quote(str(worker))+' "$@"\n');launcher.chmod(0o700)
            config=root/'config.json';config.write_text('{}')
            rules=root/'rules.json';rules.write_text('{}')
            text=Path(__file__).with_name('rerun-spectroscopy-repairs.sh').read_text()
            text=text.replace('repair_directory=/cmod/trees/archives/repaired-shots','repair_directory='+shlex.quote(str(directory)))
            text=text.replace('repair_command=$HOME/.local/lib/nci-repair/nci-repair','repair_command='+shlex.quote(str(launcher)))
            text=text.replace('a100_config=/tmp/nci-repair-a100.json','a100_config='+shlex.quote(str(config)))
            text=text.replace('node_rules=/tmp/nci-repair-linux/node-rules.spectroscopy.json','node_rules='+shlex.quote(str(rules)))
            text=text.replace('curl -fsS http://127.0.0.1:11435/api/tags','true')
            if mode=='endpoint_failure':
                endpoint=root/'endpoint-helper';counter=root/'endpoint-count'
                endpoint.write_text('#!/bin/sh\ncount=0\nif [ -f '+shlex.quote(str(counter))+' ]; then read -r count < '+shlex.quote(str(counter))+'; fi\ncount=$((count+1))\nprintf "%s\\n" "$count" > '+shlex.quote(str(counter))+'\nif [ "$count" -eq 2 ]; then echo "endpoint down" >&2; exit 28; fi\n')
                endpoint.chmod(0o700)
                text=text.replace('true --connect-timeout 5 --max-time 15',shlex.quote(str(endpoint)))
            if mode=='delete_failure':
                delete=root/'delete-helper'
                delete.write_text('#!/bin/sh\nif [ "$1" = '+shlex.quote(str(directory/'spectroscopy_5.tree'))+' ]; then echo "delete failed" >&2; exit 9; fi\nexec /bin/rm -f -- "$@"\n')
                delete.chmod(0o700)
                text=text.replace('if rm -f -- ', 'if '+shlex.quote(str(delete))+' ')
            script=root/'loop.sh';script.write_text(text)
            logs_root=root/'run logs'
            result=subprocess.run(['bash',str(script)],capture_output=True,text=True,
                                  env=dict(os.environ,NCI_REPAIR_RERUN_LOG_ROOT=str(logs_root)))
            self.assertEqual(unrelated.read_text(),'keep other tree')
            for shot in shots:self.assertEqual((directory/f'spectroscopy_{shot}.repair.lock').read_text(),'keep lock')
            files={p.name:p.read_text() for p in directory.iterdir() if not p.name.endswith('.lock')}
            calls=[json.loads(line) for line in log.read_text().splitlines()]
            logs={}
            for run in logs_root.glob('run-*'):
                self.assertEqual(run.stat().st_mode&0o777,0o700)
                for path in run.iterdir():
                    self.assertEqual(path.stat().st_mode&0o777,0o600)
                    logs[path.name]=path.read_text()
            return result,files,calls,logs

    def test_loop_deletes_only_five_repaired_files_and_forces_fresh_model_run(self):
        result,files,calls,logs=self.exercise('success')
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual([call[1] for call in calls if '--fresh' in call],['5','6'])
        self.assertTrue(all(value=='new' for name,value in files.items() if name.startswith('spectroscopy_')))
        self.assertIn('2 shots; 2 succeeded; 0 failed',result.stdout)
        self.assertEqual(logs['successes.txt'],'5\n6\n')
        self.assertEqual(logs['failures.txt'],'')
        self.assertEqual(logs['shots.txt'],'5\n6\n')
        for shot in (5,6):
            self.assertIn('worker stdout:',logs[f'spectroscopy_{shot}.log'])
            self.assertIn('worker stderr:',logs[f'spectroscopy_{shot}.log'])
            self.assertIn('Result: SUCCESS',logs[f'spectroscopy_{shot}.log'])
        self.assertIn('Successful shots: 5 6',logs['summary.txt'])

    def test_loop_refuses_old_cli_or_ineligible_original_before_deleting(self):
        for mode in ('old_version','ineligible'):
            result,files,calls,logs=self.exercise(mode)
            self.assertNotEqual(result.returncode,0)
            self.assertTrue(all(value=='old' for name,value in files.items() if name.startswith('spectroscopy_')))
            self.assertFalse(any('--fresh' in call for call in calls))
            if mode=='ineligible':
                rows=list(csv.DictReader(io.StringIO(logs['results.tsv']),delimiter='\t'))
                self.assertEqual([r['phase'] for r in rows],['eligibility','eligibility'])
                self.assertEqual([r['exit_code'] for r in rows],['3','3'])
                self.assertIn('2 shots; 0 succeeded; 2 failed',logs['summary.txt'])

    def test_loop_continues_after_a_repair_failure_and_summarizes_both_results(self):
        result,files,calls,logs=self.exercise('repair_failure')
        self.assertEqual(result.returncode,1)
        self.assertFalse(any(name.startswith('spectroscopy_5.') for name in files))
        self.assertTrue(all(value=='new' for name,value in files.items() if name.startswith('spectroscopy_6.')))
        self.assertEqual([call[1] for call in calls if '--fresh' in call],['5','6'])
        self.assertEqual(logs['successes.txt'],'6\n')
        self.assertEqual(logs['failures.txt'],'5\n')
        rows=list(csv.DictReader(io.StringIO(logs['results.tsv']),delimiter='\t'))
        self.assertEqual([(r['shot'],r['status'],r['phase'],r['exit_code']) for r in rows],
                         [('5','FAILED','repair','7'),('6','SUCCESS','repair','0')])
        self.assertIn('2 shots; 1 succeeded; 1 failed',logs['summary.txt'])
        self.assertIn('Failed shots: 5',result.stdout)
        self.assertIn('Result: FAILED; phase: repair; exit code: 7',logs['spectroscopy_5.log'])

    def test_loop_continues_after_an_ineligible_original_without_deleting_it(self):
        result,files,calls,logs=self.exercise('first_ineligible')
        self.assertEqual(result.returncode,1)
        self.assertTrue(all(value=='old' for name,value in files.items() if name.startswith('spectroscopy_5.')))
        self.assertTrue(all(value=='new' for name,value in files.items() if name.startswith('spectroscopy_6.')))
        self.assertEqual([call[1] for call in calls if '--fresh' in call],['6'])
        self.assertIn('1 succeeded; 1 failed',logs['summary.txt'])

    def test_loop_continues_after_a_deletion_failure(self):
        result,files,calls,logs=self.exercise('delete_failure')
        self.assertEqual(result.returncode,1)
        self.assertTrue(all(value=='old' for name,value in files.items() if name.startswith('spectroscopy_5.')))
        self.assertTrue(all(value=='new' for name,value in files.items() if name.startswith('spectroscopy_6.')))
        rows=list(csv.DictReader(io.StringIO(logs['results.tsv']),delimiter='\t'))
        self.assertEqual((rows[0]['phase'],rows[0]['exit_code']),('deletion','9'))
        self.assertIn('delete failed',logs['spectroscopy_5.log'])

    def test_loop_reports_an_empty_shot_list(self):
        result,files,calls,logs=self.exercise('empty')
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('0 shots; 0 succeeded; 0 failed',logs['summary.txt'])
        self.assertIn('Successful shots: (none)',logs['summary.txt'])
        self.assertEqual(logs['shots.txt'],'')

    def test_loop_skips_deletion_if_a100_endpoint_fails_for_a_shot(self):
        result,files,calls,logs=self.exercise('endpoint_failure')
        self.assertEqual(result.returncode,1)
        self.assertTrue(all(value=='old' for name,value in files.items() if name.startswith('spectroscopy_5.')))
        self.assertTrue(all(value=='new' for name,value in files.items() if name.startswith('spectroscopy_6.')))
        self.assertEqual([call[1] for call in calls if '--fresh' in call],['6'])
        rows=list(csv.DictReader(io.StringIO(logs['results.tsv']),delimiter='\t'))
        self.assertEqual((rows[0]['phase'],rows[0]['exit_code']),('a100_endpoint','28'))
        self.assertIn('endpoint down',logs['spectroscopy_5.log'])


if __name__=='__main__':unittest.main()

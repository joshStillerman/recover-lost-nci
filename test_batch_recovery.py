import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import struct
import subprocess
import tempfile
import unittest

from batch_recover import run_batch, read_shots, profile, donor_set, inventory
from repair_session import prepare
from recovery_rules import fit_interval
from test_nci_recover import tree


def args(source,out,shots,**options):
    defaults=dict(source=str(source),out=str(out),shots=str(shots),tree='t',mode='proposed',neighbours=1,
                  max_shot_distance=None,array_header_bytes='auto',validation='off',lib=None,
                  test_intact=False,resume=False,validation_timeout=60,lookup='inventory',tree_path=None,filename_search_limit=1000,
                  interpolation='obvious',trend_neighbours=3,logbook_snapshot=None,
                  logbook_model=None,logbook_endpoint='http://127.0.0.1:11434',node_rules=None)
    defaults.update(options)
    return argparse.Namespace(**defaults)


def inline_nci(value):
    data=bytearray(84)
    data[46],data[60],data[61]=1,1,8
    struct.pack_into('<I',data,62,12)
    struct.pack_into('<i',data,72,value)
    return data


class BatchTests(unittest.TestCase):
    def setUp(self):
        profile.cache_clear()
        self.temp=tempfile.TemporaryDirectory(prefix='nci batch test ')
        self.root=Path(self.temp.name);self.source=self.root/'archive';self.source.mkdir()
        self.out=self.root/'output'
        for shot,value in ((999,17),(1000,17),(1003,17)):
            (self.source/f't_{shot}.tree').write_bytes(tree())
            (self.source/f't_{shot}.datafile').write_bytes(b'')
            (self.source/f't_{shot}.characteristics').write_bytes(inline_nci(value))
        for ext,data in [('tree',tree()),('datafile',b'')]:
            (self.source/f't_1001.{ext}').write_bytes(data)
        self.shots=self.root/'shots.txt';self.shots.write_text('1001\n')

    def tearDown(self):
        self.temp.cleanup()
        profile.cache_clear()

    def run_batch(self,**options):
        with contextlib.redirect_stdout(io.StringIO()):
            return run_batch(args(self.source,self.out,self.shots,**options))

    def add_shot(self,shot,value):
        (self.source/f't_{shot}.tree').write_bytes(tree())
        (self.source/f't_{shot}.datafile').write_bytes(b'')
        (self.source/f't_{shot}.characteristics').write_bytes(inline_nci(value))

    def test_bracketing_prioritizes_other_side_over_extra_earlier_shots(self):
        donors,_=donor_set(inventory(self.source,'t'),1001,1,None)
        self.assertEqual([d['shot'] for d in donors],[1000,1003])

    def test_equal_gap_conflict_chooses_before(self):
        self.add_shot(1002,18)
        self.run_batch()
        report=json.loads((self.out/'summary.json').read_text())[0]
        self.assertEqual(report['primary_donor'],1000)
        self.assertEqual(report['donors_after'],[1002])
        self.assertEqual(report['counts']['extra_suspicious_inline'],1)
        nci=next(Path(report['stage']).glob('*.characteristics')).read_bytes()
        self.assertEqual(struct.unpack_from('<i',nci,72)[0],17)
        self.assertIn('before chosen as donor',report['logbook_text'])

    def test_unequal_gap_conflict_chooses_closer_after(self):
        (self.source/'t_1000.characteristics').write_bytes(b'bad')
        self.add_shot(1002,18)
        self.run_batch()
        report=json.loads((self.out/'summary.json').read_text())[0]
        self.assertEqual(report['primary_donor'],1002)
        self.assertEqual(report['donors_before'],[999])
        self.assertEqual(report['counts']['extra_suspicious_inline'],1)
        nci=next(Path(report['stage']).glob('*.characteristics')).read_bytes()
        self.assertEqual(struct.unpack_from('<i',nci,72)[0],18)
        self.assertIn('after chosen as donor',report['logbook_text'])

    def test_searches_outward_past_missing_and_invalid_shots(self):
        (self.source/'t_1000.characteristics').write_bytes(b'bad')
        (self.source/'t_1002.tree').write_bytes(tree())  # incomplete triplet
        (self.source/'t_1003.characteristics').write_bytes(b'bad')
        self.add_shot(1004,17)
        donors,notes=donor_set(inventory(self.source,'t'),1001,1,None)
        self.assertEqual([d['shot'] for d in donors],[999,1004])
        self.assertTrue(any('1000 rejected' in note for note in notes))
        self.assertTrue(any('1003 rejected' in note for note in notes))

    def test_missing_side_is_not_replaced_with_more_same_side_donors(self):
        (self.source/'t_1003.characteristics').unlink()
        self.run_batch()
        report=json.loads((self.out/'summary.json').read_text())[0]
        self.assertFalse(report['bracketed'])
        self.assertEqual(report['donors_before'],[1000])
        self.assertEqual(report['donors_after'],[])
        self.assertEqual(report['counts']['consensus_inline'],0)
        self.assertEqual(report['counts']['provisional_inline'],1)
        self.assertIn('No usable intact donor after',report['logbook_text'])

    def test_resume_reconsiders_new_closer_bracketing_donor(self):
        self.run_batch()
        self.add_shot(1002,18)
        self.run_batch(resume=True)
        report=json.loads((self.out/'summary.json').read_text())[0]
        self.assertEqual(report['revision'],2)
        self.assertEqual(report['donors_after'],[1002])
        self.assertEqual(report['counts']['extra_suspicious_inline'],1)

    def test_progression_and_resume_reconsider_added_context(self):
        for shot in (998,999,1000,1002,1003):
            self.add_shot(shot,0)
            nci=bytearray(84)
            from batch_recover import put_inline
            put_inline(nci,1,52,struct.pack('<f',(shot-998)*10.))
            (self.source/f't_{shot}.characteristics').write_bytes(nci)
        self.run_batch()
        report=json.loads((self.out/'summary.json').read_text())[0]
        self.assertEqual(report['counts']['interpolated_inline'],1)
        self.assertEqual(report['counts']['data_inferences'],0)
        self.assertEqual(report['counts']['provisional_inline'],0)
        data=next(Path(report['stage']).glob('*.characteristics')).read_bytes()
        self.assertEqual(struct.unpack_from('<f',data,72)[0],30.)
        self.assertIn('INTERPOLATED value 30.0',report['logbook_text'])
        self.add_shot(1004,0)
        nci=bytearray(84);put_inline(nci,1,52,struct.pack('<f',60.))
        (self.source/'t_1004.characteristics').write_bytes(nci)
        self.run_batch(resume=True)
        report=json.loads((self.out/'summary.json').read_text())[0]
        self.assertEqual(report['revision'],2)
        self.assertEqual(report['donors_before'],[1000])
        self.assertEqual(report['donors_after'],[1002])
        self.assertIn(1004,report['trend_context_donors'])

    def test_list_failures_resume_and_integrity(self):
        self.shots.write_text('1001,1002 # missing datafile\n1000\n1001\n')
        (self.source/'t_1002.tree').write_bytes(tree())
        self.assertEqual(self.run_batch(),1)
        summaries=json.loads((self.out/'summary.json').read_text())
        self.assertEqual([r['status'] for r in summaries],['proposed','failed','skipped_intact'])
        self.assertEqual(summaries[0]['counts']['consensus_inline'],1)
        self.assertIn('1000',summaries[0]['logbook_text'])
        self.assertIn('1003',summaries[0]['logbook_text'])
        self.assertEqual(summaries[0]['donors_before'],[1000])
        self.assertEqual(summaries[0]['donors_after'],[1003])
        self.assertFalse((self.source/'t_1001.characteristics').exists())
        self.shots.write_text('1001\n')
        self.assertEqual(self.run_batch(resume=True),0)
        db=sqlite3.connect(self.out/'repairs.sqlite')
        self.assertEqual(db.execute('SELECT count(*) FROM repairs WHERE shot=1001').fetchone()[0],1)
        stage=Path(summaries[0]['stage']);(stage/'t_1001.characteristics').write_bytes(b'corrupt')
        self.assertEqual(self.run_batch(resume=True),0)
        self.assertEqual(db.execute('SELECT count(*) FROM repairs WHERE shot=1001').fetchone()[0],2)
        db.close()

    def test_disagreement_and_conservative_omission(self):
        (self.source/'t_1003.characteristics').write_bytes(inline_nci(18))
        self.assertEqual(self.run_batch(mode='conservative'),0)
        report=json.loads((self.out/'summary.json').read_text())[0]
        self.assertEqual(report['counts']['questionable_inline'],1)
        self.assertEqual(report['counts']['extra_suspicious_inline'],1)
        self.assertEqual(report['counts']['provisional_inline'],0)
        self.assertIn('primary value 17',report['logbook_text'])
        self.assertIn('value=18',report['logbook_text'])
        self.assertFalse(any(next(Path(report['stage']).glob('*.characteristics')).read_bytes()))

    def test_refuses_output_inside_archive_and_bad_shot_list(self):
        with self.assertRaises(ValueError):
            run_batch(args(self.source,self.source/'output',self.shots))
        self.shots.write_text('1001; rm anything')
        with self.assertRaises(ValueError):read_shots(self.shots)

    def test_intact_reconstruction_is_disabled(self):
        with self.assertRaises(ValueError):self.run_batch(test_intact=True)

    def test_cited_logbook_value_can_replace_consensus_with_provenance(self):
        from unittest.mock import patch
        snapshot=self.root/'logbook.json';snapshot.write_text(json.dumps(dict(format_version=1,rows=[])))
        rules=self.root/'rules.json';rules.write_text('{}')
        path='\\TOP.A'
        claim=dict(dtype=8,meaningful_value_hex=struct.pack('<i',25).hex(),value=25,storage_unit='unit',
                   dbkey=123,quote='Documented setting 25 unit',caveat='Inferred, not original bits')
        with patch('batch_recover.extract_logbook',return_value=({path:claim},dict(claims=[]))):
            self.run_batch(logbook_snapshot=str(snapshot),logbook_model='test',node_rules=str(rules))
        report=json.loads((self.out/'summary.json').read_text())[0]
        self.assertEqual(report['counts']['logbook_inferences'],1)
        self.assertEqual(report['counts']['consensus_inline'],0)
        self.assertIn('entry 123',report['logbook_text'])
        data=next(Path(report['stage']).glob('*.characteristics')).read_bytes()
        self.assertEqual(struct.unpack_from('<i',data,72)[0],25)

    def test_acknowledgement_and_shell_path_restore(self):
        self.assertEqual(self.run_batch(),0)
        prepare_args=argparse.Namespace(database=str(self.out/'repairs.sqlite'),repair_id='t-1001-r1',
            acknowledge=None,tmp_root=str(self.root),allow_unvalidated=True)
        with contextlib.redirect_stdout(io.StringIO()),self.assertRaises(ValueError):prepare(prepare_args)
        self.assertFalse(list(self.root.glob('mds-repair-*')))
        for initial in (None,'','/old tree path;other'):
            prepare_args.acknowledge='t-1001-r1'
            with contextlib.redirect_stdout(io.StringIO()):overlay=prepare(prepare_args)
            self.assertEqual(overlay.stat().st_mode&0o777,0o700)
            self.assertEqual((overlay/'t_1001.datafile').stat().st_mode&0o777,0o400)
            env=dict(os.environ,ACT=str(overlay/'activate.sh'),DEACT=str(overlay/'deactivate.sh'),
                     default_tree_path='/default path;second',OVERLAY=str(overlay))
            env.pop('t_path',None)
            if initial is not None:env['t_path']=initial
            script='''. "$ACT" || exit 1
test "$t_path" = "$OVERLAY;${INITIAL:-$default_tree_path}" || exit 3
. "$DEACT" || exit 4
if [ "$ORIGIN_SET" = yes ]; then
  test "${t_path+x}" = x && test "$t_path" = "$INITIAL" || exit 5
else
  test "${t_path+x}" != x || exit 6
fi
'''
            env['INITIAL']=initial or '';env['ORIGIN_SET']='no' if initial is None else 'yes'
            result=subprocess.run(['/bin/bash','-c',script],env=env,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertFalse(overlay.exists())
            self.assertFalse((self.source/'t_1001.characteristics').exists())
        db=sqlite3.connect(self.out/'repairs.sqlite')
        self.assertEqual(db.execute('SELECT count(*) FROM sessions WHERE closed_utc IS NOT NULL').fetchone()[0],3)
        db.close()

    def test_rejects_tampered_proposal(self):
        self.run_batch()
        report=json.loads((self.out/'summary.json').read_text())[0]
        next(Path(report['stage']).glob('*.characteristics')).write_bytes(b'changed')
        options=argparse.Namespace(database=str(self.out/'repairs.sqlite'),repair_id='t-1001-r1',
            acknowledge='t-1001-r1',tmp_root=str(self.root),allow_unvalidated=True)
        with contextlib.redirect_stdout(io.StringIO()),self.assertRaises(ValueError):prepare(options)

    def test_time_interval_fit(self):
        from recovery_rules import f32
        times=[f32(-.12+f32(i*f32(.0562))) for i in range(35)]
        fit=fit_interval(times)
        self.assertEqual(fit['interval'],f32(.0562))
        self.assertIsNone(fit_interval([0,1,2,19,20]))

    def test_nested_views_require_reverse_deactivation(self):
        self.run_batch()
        options=argparse.Namespace(database=str(self.out/'repairs.sqlite'),repair_id='t-1001-r1',
            acknowledge='t-1001-r1',tmp_root=str(self.root),allow_unvalidated=True)
        with contextlib.redirect_stdout(io.StringIO()):
            first=prepare(options);second=prepare(options)
        env=dict(os.environ,A1=str(first/'activate.sh'),A2=str(second/'activate.sh'),
            D1=str(first/'deactivate.sh'),D2=str(second/'deactivate.sh'))
        env.pop('t_path',None)
        code='''. "$A1" || exit 1
. "$A2" || exit 2
. "$D1"
test "$?" = 2 || exit 3
. "$D2" || exit 4
. "$D1" || exit 5
test "${t_path+x}" != x || exit 6
'''
        shell=shutil.which('zsh') or '/bin/bash'
        result=subprocess.run([shell,'-c',code],env=env,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertFalse(first.exists());self.assertFalse(second.exists())


if __name__=='__main__':unittest.main()

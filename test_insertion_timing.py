import contextlib
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from batch_recover import apply_progressions, draft_logbook, put_inline, qualify_inline, run_batch
from insertion_timing import acquisition_references, inline_timing, WITHHELD
from nci_recover import decode_nci, offset_to_rfa
from test_batch_recovery import args
from test_nci_recover import fragment

TICKS = 10_000_000
BASE = 44_600_000_000_000_000
VALUE = '\\TOP:VALUE'


def donor(shot, value, delay=-10):
    nodes = [dict(node=0,path=VALUE,name='VALUE',usage=5,linked=True),
             dict(node=1,path='\\TOP:DIG:INPUT_1',name='INPUT_1',usage=6,linked=True)]
    nci = bytearray(84)
    put_inline(nci,0,52,struct.pack('<f',value))
    nci[60],nci[61] = 1,8
    struct.pack_into('<I',nci,62,12)
    anchor = BASE + shot * 1000 * TICKS
    struct.pack_into('<Q',nci,6,anchor + delay * TICKS)
    struct.pack_into('<Q',nci,48,anchor)
    return dict(shot=shot,nodes=nodes,nci=nci,by_path={n['path']:n for n in nodes})


class InsertionTimingTests(unittest.TestCase):
    def test_decodes_the_packed_unaligned_timestamp(self):
        rec = bytearray(42)
        struct.pack_into('<Q',rec,6,BASE)
        self.assertEqual(decode_nci(rec)['time_inserted'],BASE)

    def test_anchor_uses_only_populated_external_input_signals(self):
        d = donor(4,40)
        good = acquisition_references([d])[4]
        self.assertEqual(good['anchor']['path'],'\\TOP:DIG:INPUT_1')
        for change in ('empty','zero_timestamp','inline','wrong_usage','wrong_name'):
            item = donor(4,40)
            if change=='empty':struct.pack_into('<I',item['nci'],62,0)
            elif change=='zero_timestamp':struct.pack_into('<Q',item['nci'],48,0)
            elif change=='inline':item['nci'][46]=1
            elif change=='wrong_usage':item['nodes'][1]['usage']=5
            else:item['nodes'][1]['name']='INPUT_1_GAIN'
            self.assertEqual(acquisition_references([item])[4]['status'],'unavailable',change)

    def test_reused_timestamp_cannot_be_a_shot_time_reference(self):
        a,b=donor(4,40),donor(6,60)
        struct.pack_into('<Q',b['nci'],48,struct.unpack_from('<Q',a['nci'],48)[0])
        refs=acquisition_references([a,b])
        self.assertEqual(refs[4]['status'],'unavailable')
        self.assertEqual(len(refs[4]['excluded_reused_timestamps']),1)

    def test_compare_each_donor_against_its_own_acquisition(self):
        donors=[donor(4,40,-10),donor(6,60,20)]
        evidence=inline_timing(VALUE,5,donors,acquisition_references(donors))
        self.assertEqual([e['postshot'] for e in evidence],[False,True])
        self.assertEqual([e['seconds_after_acquisition_proxy'] for e in evidence],[-10,20])
        self.assertNotEqual(evidence[0]['acquisition_anchor']['time_inserted_ticks'],
                            evidence[1]['acquisition_anchor']['time_inserted_ticks'])

    def qualify(self,donors):
        nodes=[dict(node=0,path=VALUE,usage=5,linked=True)]
        rows=[dict(node=0,path=VALUE,candidate_count=0,status='no_candidate',selected_head=None)]
        output=bytearray(42)
        decisions=qualify_inline(output,dict(nodes=nodes),rows,donors,'proposed',5)
        return output,rows,decisions,nodes

    def test_conflict_and_late_write_withholds_and_blocks_interpolation(self):
        output,rows,decisions,nodes=self.qualify([donor(4,40),donor(6,60,20)])
        self.assertFalse(any(output))
        self.assertEqual(rows[0]['status'],WITHHELD)
        self.assertFalse(decisions[0]['applied'])
        with patch('batch_recover.propose_progression') as estimate:
            review=apply_progressions(output,dict(nodes=nodes),rows,decisions,
                                      [donor(3,30),donor(4,40),donor(6,60)],5,'proposed')
        estimate.assert_not_called()
        self.assertFalse(review[0]['applied'])

    def test_consensus_and_pre_acquisition_values_are_not_withheld(self):
        for donors,expected in [([donor(4,40,20),donor(6,40,20)],'inferred_inline_consensus'),
                                ([donor(4,40),donor(6,60)],'provisional_inline_donor')]:
            output,rows,decisions,_=self.qualify(donors)
            self.assertEqual(rows[0]['status'],expected)
            self.assertTrue(decisions[0]['applied'])
            self.assertEqual(decode_nci(output)['time_inserted'],0)

    def test_missing_timestamps_are_unknown_not_postshot(self):
        donors=[donor(4,40),donor(6,60)]
        for d in donors:struct.pack_into('<Q',d['nci'],6,0)
        output,rows,decisions,_=self.qualify(donors)
        self.assertEqual(rows[0]['status'],'provisional_inline_donor')
        self.assertTrue(all(e['postshot'] is None for e in decisions[0]['insertion_timing']))

    def test_real_external_candidates_are_never_withheld(self):
        nodes=[dict(node=0,path=VALUE,usage=5,linked=True)]
        rows=[dict(candidate_count=1,status='unique',selected_head=0)]
        output=bytearray(b'unchanged')
        decisions=qualify_inline(output,dict(nodes=nodes),rows,[donor(4,40,20),donor(6,60,20)],'proposed',5)
        self.assertEqual(decisions,[])
        self.assertEqual(output,b'unchanged')

    def test_logbook_has_a_separate_withheld_category_and_evidence(self):
        _,_,decisions,_=self.qualify([donor(4,40,20),donor(6,60,30)])
        report=dict(tree='t',shot=5,repair_id='test',status='proposed',created_utc='test',stage='/tmp/test',
                    counts=dict(withheld_postshot_inline=1),inline_decisions=decisions)
        text=draft_logbook(report)
        self.assertIn('WITHHELD — likely computed after acquisition: 1',text)
        self.assertIn(VALUE,text)
        self.assertIn('INPUT_1',text)
        self.assertIn('+20.0000000 s',text)
        self.assertIn('not to the damaged target shot',text)

    def test_pipeline_cannot_refill_with_target_data_logbook_or_progression(self):
        with tempfile.TemporaryDirectory(prefix='nci postshot ') as temporary:
            root=Path(temporary);source=root/'source';source.mkdir()
            raw_tree=bytearray(1024);raw_tree[0]=1
            struct.pack_into('<I',raw_tree,20,4)
            for i,name in enumerate(('TOP','VALUE','INPUT_1','INPUT_02')):
                offset=512+i*36
                raw_tree[offset:offset+12]=name.encode().ljust(12,b' ')
                if i:struct.pack_into('<i',raw_tree,offset+12,-i*36)
                if i and i<3:struct.pack_into('<i',raw_tree,offset+20,36)
                raw_tree[offset+28]=1 if i==0 else 5 if i==1 else 6
            struct.pack_into('<i',raw_tree,512+24,36)
            payload=struct.pack('<HBBIi',4,8,1,8,7)
            data=fragment(payload,node=2)+fragment(payload,node=3)
            for shot in (3,4,5,6):
                base=source/f'spectroscopy_{shot}'
                base.with_suffix('.tree').write_bytes(raw_tree)
                base.with_suffix('.datafile').write_bytes(data)
                if shot==5:continue
                nci=bytearray(168);anchor=BASE+shot*1000*TICKS
                put_inline(nci,1,52,struct.pack('<f',shot*10.))
                struct.pack_into('<Q',nci,42+6,anchor+20*TICKS)
                for node,head in ((2,0),(3,24)):
                    offset=node*42
                    nci[offset+18],nci[offset+19]=1,8
                    struct.pack_into('<Q',nci,offset+6,anchor+(node-2)*TICKS)
                    struct.pack_into('<I',nci,offset+20,12)
                    nci[offset+31:offset+37]=offset_to_rfa(head)
                    struct.pack_into('<I',nci,offset+37,12)
                base.with_suffix('.characteristics').write_bytes(nci)
            shots=root/'shots';shots.write_text('5\n')
            snapshot=root/'logbook.json';snapshot.write_text(json.dumps(dict(format_version=1,rows=[])))
            rules=root/'rules.json';rules.write_text('{}')
            path='\\TOP.VALUE'
            target_inference={path:dict(dtype=52,value=struct.pack('<f',50),status='inferred_saved_time_axis',rationale='test',evidence={})}
            claim=dict(dtype=52,meaningful_value_hex=struct.pack('<f',50).hex())
            with patch('batch_recover.chromex_inferences',return_value=target_inference), \
                 patch('batch_recover.extract_logbook',return_value=({path:claim},dict(policy='mock'))), \
                 contextlib.redirect_stdout(io.StringIO()):
                result=run_batch(args(source,root/'output',shots,tree='spectroscopy',logbook_snapshot=str(snapshot),
                                      logbook_model='mock',node_rules=str(rules)))
            self.assertEqual(result,0)
            report=json.loads((root/'output/summary.json').read_text())[0]
            self.assertEqual(report['counts']['withheld_postshot_inline'],1)
            self.assertEqual(report['counts']['interpolated_inline'],0)
            self.assertEqual(report['counts']['data_inferences'],0)
            self.assertEqual(report['counts']['logbook_inferences'],0)
            self.assertFalse(claim['applied'])
            nci=next(Path(report['stage']).glob('*.characteristics')).read_bytes()
            self.assertEqual(decode_nci(nci[42:84])['kind'],'empty')
            self.assertFalse((source/'spectroscopy_5.characteristics').exists())
            self.assertIn('WITHHELD — likely computed after acquisition',report['logbook_text'])


if __name__=='__main__':
    unittest.main()

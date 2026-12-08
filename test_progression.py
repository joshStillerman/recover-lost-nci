import json
from pathlib import Path
import struct
import tempfile
import unittest

from batch_recover import apply_progressions,put_inline
from logbook_support import shot_context,path_evidence
from progression import fit_progression,encode_float,decode_float,propose_progression


def samples(values):
    return [dict(shot=shot,value=value) for shot,value in values]


def donor(shot,value,path='\\TOP.TEST:VALUE'):
    node=dict(node=0,path=path,usage=5)
    nci=bytearray(42);put_inline(nci,0,52,struct.pack('<f',value))
    return dict(shot=shot,by_path={path:node},nodes=[node],nci=bytes(nci))


class ProgressionTests(unittest.TestCase):
    def test_bracket_and_corroboration_required(self):
        for data,target in [([(4,40),(6,60)],5), ([(3,30),(4,40),(6,60)],7)]:
            self.assertIsNone(fit_progression(samples(data),target,52)[0])
        estimate,_=fit_progression(samples([(3,30),(4,40),(6,60)]),5,52)
        self.assertEqual(estimate['estimate'],50)
        self.assertEqual(estimate['weight'],.5)

    def test_local_regime_and_excluded_evidence(self):
        data=[(3,3933.95166015625),(4,3934.685546875),(6,3936.1533203125),
              (7,3959.701171875),(8,3960.43896484375)]
        estimate,_=fit_progression(samples(data),5,52)
        self.assertEqual(estimate['estimate'],3935.41943359375)
        self.assertEqual([s['shot'] for s in estimate['local_samples']],[3,4,6])
        self.assertEqual([s['shot'] for s in estimate['excluded_samples']],[7,8])
        self.assertGreater(estimate['regime_breaks'][0]['slope_ratio'],5)

    def test_rejects_step_gradual_drift_and_roundoff(self):
        for data in [[(3,10),(4,10),(6,20),(7,20)],
                     [(3,30),(4,40),(6,60),(7,75)],
                     [(3,1),(4,1.0000001),(6,1.0000003)]]:
            self.assertIsNone(fit_progression(samples(data),5,52)[0])

    def test_float_encodings_and_finite_requirement(self):
        for dtype in [10,52,53]:
            for value in [0.,-123.25,3935.41943359375]:
                self.assertEqual(decode_float(dtype,encode_float(dtype,value)),value)
        self.assertIsNone(decode_float(52,struct.pack('<f',float('nan'))))
        self.assertIsNone(decode_float(8,struct.pack('<i',42)))

    def test_native_storage_rounding_and_missing_path(self):
        donors=[donor(3,30),donor(4,40),donor(6,60)]
        proposed,review=propose_progression('\\TOP.TEST:VALUE',5,5,donors)
        self.assertTrue(review['accepted'])
        self.assertEqual(struct.unpack('<f',proposed['value'])[0],50.)
        donors[1]['by_path']={}
        proposed,review=propose_progression('\\TOP.TEST:VALUE',5,5,donors)
        self.assertIsNone(proposed)
        self.assertFalse(review['accepted'])
        self.assertEqual(review['observations'][1]['unavailable'],'path or usage changes')

    def test_data_precedence_conservative_mode_and_daq_veto(self):
        path='\\TOP.TEST:VALUE';nodes=[dict(node=0,path=path,usage=5)]
        donors=[donor(3,30),donor(4,40),donor(6,60)]
        for mode,status,context,expected in [
            ('proposed','provisional_inline_donor',None,'inferred_interpolated_progression'),
            ('conservative','no_candidate',None,'no_candidate'),
            ('proposed','inferred_saved_time_axis',None,'inferred_saved_time_axis'),
            ('proposed','provisional_inline_donor',dict(acquisition_failures=[dict(device='\\TOP.TEST')]),'provisional_inline_donor')]:
            output=bytearray(42);put_inline(output,0,52,struct.pack('<f',40))
            rows=[dict(status=status)];decisions=[dict(node=0,path=path,questionable=True)]
            reviews=apply_progressions(output,dict(nodes=nodes),rows,decisions,donors,5,mode,context)
            self.assertEqual(rows[0]['status'],expected)
            self.assertEqual(reviews[0]['applied'],expected=='inferred_interpolated_progression')


class LogbookTests(unittest.TestCase):
    def test_failure_paths_voided_entries_and_scope(self):
        rows=[]
        for key,shot,voided in [(1,5,None),(2,4,None),(3,6,'voided'),(4,8,None),(5,None,None)]:
            rows.append(dict(dbkey=key,shot=shot,run=1,topic='DAQ_ERRORS',voided=voided,
                             text='\\CMOD::TOP.SPECTROSCOPY.HIREX.CAMAC:HIREX_5:INIT_ACTION\nerror'))
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'snapshot.json'
            path.write_text(json.dumps(dict(format_version=1,rows=rows)))
            context=shot_context(path,'spectroscopy',5,[4,6])
        self.assertEqual([r['dbkey'] for r in context['entries']],[1,2,5])
        self.assertEqual(len(path_evidence(context,'\\TOP.HIREX.CAMAC:HIREX_5:WAVELENGTH')),3)
        self.assertEqual(path_evidence(context,'\\TOP.HIREX.CAMAC:HIREX_4:WAVELENGTH'),[])
        self.assertEqual(context['excluded_voided_entries'],1)


if __name__=='__main__':unittest.main()

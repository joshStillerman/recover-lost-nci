"""Scientific unit and scope checks for the spectroscopy rule profile."""
import json
from pathlib import Path
import unittest

from logbook_model import qualify_claims
from progression import decode_float

HERE=Path(__file__).resolve().parent
RULE_FILE=next(p for p in [HERE/'node-rules.spectroscopy.json',HERE.parent/'node-rules.spectroscopy.json'] if p.exists())
RULES=json.loads(RULE_FILE.read_text())
SHOT=1000616005


class SpectroscopyRuleTests(unittest.TestCase):
    def qualify(self,path,quote,value,unit,dtype=10,nature='observed_setting'):
        claim=dict(path=path,dbkey=1,quote=quote,value=value,units=unit,applies_to_shot=SHOT,nature=nature)
        context=dict(entries=[dict(dbkey=1,guid='cited-entry',shot=SHOT,text=quote,voided=None)])
        return qualify_claims([claim],context,RULES,SHOT,[dict(path=path,donor_value=dict(dtype=dtype))])

    def test_l8501_20_hz_is_point_02_khz(self):
        path='\\TOP.HIREX.CAMAC:CLOCK:FREQ2'
        accepted,_=self.qualify(path,'HIREX clock FREQ2 was 20 Hz for this shot.',20,'Hz')
        self.assertAlmostEqual(decode_float(10,bytes.fromhex(accepted[path]['meaningful_value_hex'])),.02,places=8)

    def test_l8501_one_megahertz_is_1000_khz(self):
        path='\\TOP.HIREX.CAMAC:CLOCK:FREQ1'
        accepted,_=self.qualify(path,'HIREX clock FREQ1 was 1 MHz for this shot.',1,'MHz')
        self.assertEqual(decode_float(10,bytes.fromhex(accepted[path]['meaningful_value_hex'])),1000)

    def test_mit_clock_uses_hertz(self):
        path='\\TOP.BOLOMETER.CAMAC:AXUV_CLOCK:FREQUENCY'
        accepted,_=self.qualify(path,path+' was 100 kHz for this shot.',100,'kHz')
        self.assertEqual(decode_float(10,bytes.fromhex(accepted[path]['meaningful_value_hex'])),100000)

    def test_rf_note_does_not_become_a_hirex_clock_setting(self):
        path='\\TOP.HIREX.CAMAC:CLOCK:FREQ1'
        accepted,_=self.qualify(path,'RF transmitter carrier frequency was 1 MHz.',1,'MHz')
        self.assertEqual(accepted,{})

    def test_chromex_angstroms_convert_to_nm(self):
        path='\\TOP.CHROMEX.SETTINGS:LAMBDA_CTR'
        accepted,_=self.qualify(path,'CHROMEX central wavelength was 4050 Angstrom for this shot.',4050,'Angstrom')
        self.assertEqual(decode_float(10,bytes.fromhex(accepted[path]['meaningful_value_hex'])),405)

    def test_timing_requires_measurement(self):
        path='\\TOP.CHROMEX.CAMAC:DELTA_TIME'
        quote='CHROMEX frame spacing was measured as 56.2 ms.'
        accepted,_=self.qualify(path,quote,56.2,'ms',52,'measurement')
        self.assertAlmostEqual(decode_float(52,bytes.fromhex(accepted[path]['meaningful_value_hex'])),.0562,places=8)
        self.assertEqual(self.qualify(path,quote,56.2,'ms',52,'completed_change')[0],{})

    def test_unknown_hirex_units_are_always_withheld(self):
        path='\\TOP.HIREX.CAMAC:HIREX_1:WAVELENGTH'
        for unit in ['Angstrom','nm','mAngstrom','counts','UNVERIFIED']:
            accepted,review=self.qualify(path,'HIREX_1 wavelength was measured as 3935 '+unit+'.',3935,unit,52,'measurement')
            self.assertFalse(accepted)
            self.assertFalse(review[0]['accepted'])

    def test_all_review_only_rules_have_empty_units(self):
        for path,rule in RULES.items():
            self.assertTrue(path.startswith('\\TOP.'))
            self.assertLessEqual(rule['minimum'],rule['maximum'])
            if rule.get('review_only'):self.assertEqual(rule['units'],{})


if __name__=='__main__':unittest.main()

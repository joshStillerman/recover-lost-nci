#!/usr/bin/env python3
"""Build a reviewable proposed 005 NCI, retaining explicit inference provenance."""
from pathlib import Path
import csv
import json
import shutil
import struct
import numpy as np

from nci_recover import digest, write_json
from inspect_inline_evidence import vax_f


def main():
    stage=Path('results/validated/1000616005-consensus')
    out=Path('results/proposed-1000616005')
    out.mkdir(exist_ok=False)
    evidence=Path('results/inline-evidence/1000616005-actual')
    records=json.loads((evidence/'evidence-1000616005.json').read_text())
    by_node={r['node']:r for r in records}
    # The 35-element time array is stored directly in the signal descriptor.
    def arrays(obj):
        if isinstance(obj,dict):
            if 'array_file' in obj:yield obj
            for value in obj.values():yield from arrays(value)
        elif isinstance(obj,list):
            for value in obj:yield from arrays(value)
    time_info=[a for a in arrays(by_node[1434]['record']) if a.get('shape')==[35]]
    assert len(time_info)==1
    times=np.load(time_info[0]['array_file']).astype(np.float32)
    fitted=float(np.polyfit(np.arange(len(times)),times,1)[0])
    interval=np.float32(fitted)
    first_increment=np.float32(times[1]-times[0])
    assert interval==first_increment
    residual=float(np.max(abs((times[0]+np.arange(len(times),dtype=np.float32)*interval)-times)))
    assert residual<1e-7
    calibration=np.load(evidence/'arrays/1328-root.npy')
    donor_calibration=np.load('results/inline-evidence/1000616004/arrays/1328-root.npy')
    assert np.array_equal(calibration,donor_calibration)
    nci=bytearray((stage/'spectroscopy_1000616005.characteristics').read_bytes())
    donor=Path('/tmp/spectroscopy/spectroscopy_1000616004.characteristics').read_bytes()
    manifest=json.loads((stage/'manifest.json').read_text())
    by_selection={r['node']:r for r in manifest['selections']}
    differing=manifest['inline_consensus']['disagreements']
    decisions=[]
    for row in differing:
        node=row['node'];original=donor[node*42:(node+1)*42]
        dtype=original[19];size=struct.unpack_from('<I',original,20)[0]-8
        value=original[30:30+size]
        status='provisional_nearest_shot_004'
        rationale='No independent HIREX sensor readback or redundant value identified in recovered 005 records. Copied 004 provisionally.'
        if node==1221:
            status='inferred_wavelength_calibration_match'
            rationale='005 LAMBDA_TRUE is byte-equivalent in numeric values to 004 (369.52246..439.73663 nm), supporting the 004 setting 405 nm; not proof of the original inline bytes.'
        elif node in (1423,1424):
            dtype,size=52,4
            value=struct.pack('<f',float(times[0] if node==1423 else interval))
            status='inferred_from_saved_time_axis'
            rationale=('First time sample in 005 ANAL_SPECTRA. Same rule exactly reproduces TIME_START in intact 003 and 004.' if node==1423 else
                'Float32 interval from first difference and rounded least-squares fit to 35 saved times. Best float32 interval; maximum reconstruction residual 2.98e-8 s. Original inline bits not guaranteed.')
        new=bytearray(42)
        new[4],new[18],new[19],new[29]=1,1,dtype,size
        struct.pack_into('<I',new,20,size+8)
        new[30:30+size]=value
        nci[node*42:(node+1)*42]=new
        semantic=struct.pack('<HBBI',size,dtype,1,8)+value
        selection=by_selection[node]
        selection.update(status=status,inferred_serialized_sha256=digest(semantic),
                         meaningful_value_hex=value.hex(),rationale=rationale)
        values=[]
        for d in row['donor_values']:
            raw=bytes.fromhex(d['value'])
            values.append(float(vax_f(raw)[0]) if d['dtype']==10 else struct.unpack('<f',raw)[0])
        proposed=float(vax_f(value)[0]) if dtype==10 else struct.unpack('<f',value)[0]
        decisions.append(dict(node=node,path=row['path'],shot_003=values[0],shot_004=values[1],
                              proposed_005=proposed,status=status,rationale=rationale,
                              meaningful_value_hex=value.hex()))
    # Carry nearest-shot state/write/compression policy as an explicit proposal.
    # Keep recovered data-reference flags. Do not invent historical dates/owners.
    excluded=0x8|0x10|0x20|0x100|0x2000|0x4000
    for node in range(len(nci)//42):
        flags=struct.unpack_from('<I',donor,node*42)[0]&~excluded
        derived=struct.unpack_from('<I',nci,node*42)[0]&(0x2000|0x4000)
        struct.pack_into('<I',nci,node*42,flags|derived)
    manifest['proposed_replacement']=dict(decisions=decisions,
        policy_flags='Nearest-shot 004 state/setup/write/compression policy flags copied by node index; trees 004 and 005 are byte-identical. Data reference flags retained from recovered descriptors. Cached/version/segmented/compressible bits excluded.',
        metadata='Historical insertion timestamps, owners and status remain zero/unknown; not copied from 004.',
        time_evidence=dict(first_sample=float(times[0]),interval=float(interval),least_squares_interval=fitted,max_float32_residual=residual,samples=len(times),
                           source='005 ANAL_SPECTRA stored 35-element time dimension; misleading stored unit label bin was ignored after checking values and intact-shot TIME_START matches.'),
        input_characteristics_sha256=digest((stage/'spectroscopy_1000616005.characteristics').read_bytes()),
        donor_characteristics_sha256=digest(donor),
        caveat='Proposed replacement, not exact historical restoration. Twenty external revisions use latest-surviving-record hypothesis; 1774 inline values use two-donor consensus; 3 use 005 evidence; 12 are provisional 004 values. Empty-node status remains uncertain.')
    from collections import Counter
    manifest['summary']['selection_statuses']=dict(Counter(s['status'] for s in manifest['selections']))
    for ext in ('tree','datafile'):
        name=f'spectroscopy_1000616005.{ext}';shutil.copyfile(stage/name,out/name)
    (out/'spectroscopy_1000616005.characteristics').write_bytes(nci)
    write_json(out/'manifest.json',manifest)
    write_json(out/'inline-decisions.json',decisions)
    with (out/'inline-decisions.csv').open('w',newline='') as f:
        writer=csv.DictWriter(f,decisions[0].keys());writer.writeheader();writer.writerows(decisions)
    print(json.dumps(dict(output=str(out.resolve()),bytes=len(nci),decisions=decisions[:3]),indent=2))


if __name__=='__main__':main()

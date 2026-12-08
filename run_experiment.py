#!/usr/bin/env python3
"""Reproduce the two-shot spectroscopy experiment in a NEW output directory."""
import argparse
import csv
import json
from pathlib import Path
import shutil
import subprocess
import sys

from nci_recover import digest, write_json


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source', default='/tmp/spectroscopy')
    p.add_argument('--out', required=True)
    p.add_argument('--consensus-donor', help='optional earlier donor basename, without extension')
    args = p.parse_args()
    source, out = Path(args.source).resolve(), Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    code = Path(__file__).resolve().parent
    expected = [source/f'spectroscopy_{shot}.{ext}'
                for shot, exts in [(1000616004, ('tree', 'datafile', 'characteristics')),
                                   (1000616005, ('tree', 'datafile'))] for ext in exts]
    if args.consensus_donor:
        expected += [Path(args.consensus_donor+'.'+ext).resolve() for ext in ('tree', 'characteristics')]
    before = {str(f): digest(f.read_bytes()) for f in expected}

    def run(script, *parameters):
        subprocess.run([sys.executable, str(code/script), *map(str, parameters)], check=True)

    def scan(shot, name, policy='unique'):
        stage = out/name
        run('nci_recover.py', 'scan', '--tree', source/f'spectroscopy_{shot}.tree',
            '--datafile', source/f'spectroscopy_{shot}.datafile', '--out', stage,
            '--array-header-bytes', '24', '--policy', policy)
        return stage

    blind = scan(1000616004, '1000616004-reconstructed')
    # Only now make the withheld file available to a separate scoring process.
    run('nci_recover.py', 'score', '--stage', blind,
        '--truth', source/'spectroscopy_1000616004.characteristics')
    reference = out/'1000616004-reference'
    reference.mkdir()
    for ext in ('tree', 'datafile', 'characteristics'):
        shutil.copyfile(source/f'spectroscopy_1000616004.{ext}', reference/f'spectroscopy_1000616004.{ext}')
    run('native_validate.py', '--stage', reference, '--manifest', blind/'manifest.json')
    run('native_validate.py', '--stage', blind)
    original = json.loads((reference/'native-validation.json').read_text())
    recovered = json.loads((blind/'native-validation.json').read_text())
    by_node = {r['node']: r for r in original['records']}
    mismatch = [r['node'] for r in recovered['records'] if r != by_node.get(r['node'])]
    if mismatch:
        raise RuntimeError(f'native descriptor or expanded array differences: {mismatch}')
    comparison = json.loads((blind/'comparison.json').read_text())
    if comparison['differences'] or comparison['stats']['all_external_fields_match'] != 2048:
        raise RuntimeError('external-record reconstruction differs from reference')
    unique = scan(1000616005, '1000616005-conservative')
    latest = scan(1000616005, '1000616005-latest', 'latest')
    run('native_validate.py', '--stage', unique)
    run('native_validate.py', '--stage', latest)
    m = json.loads((latest/'manifest.json').read_text())
    ambiguous = {r['node'] for r in m['selections'] if r['status'] == 'latest_hypothesis'}
    with (out/'1000616005-alternatives.csv').open('w', newline='') as f:
        fields = ['node', 'path', 'head_offset', 'record_length', 'logical_length_32', 'sha256', 'selected_latest']
        writer = csv.DictWriter(f, fields)
        writer.writeheader()
        selected = {r['node']: r['selected_head'] for r in m['selections']}
        for candidate in m['candidates']:
            if candidate['node'] in ambiguous:
                row = {k: candidate[k] for k in fields[:-1]}
                row['selected_latest'] = candidate['head_offset'] == selected[candidate['node']]
                writer.writerow(row)
    after = {str(f): digest(f.read_bytes()) for f in expected}
    if before != after:
        raise RuntimeError('SOURCE HASHES CHANGED')
    summary = dict(source_hashes_before=before, source_hashes_after=after,
                   sources_unchanged=True,
                   reference_tree_identical_to_target=before[str(source/'spectroscopy_1000616004.tree')] == before[str(source/'spectroscopy_1000616005.tree')],
                   blind_input_files=['tree', 'datafile'],
                   calibration_note='The developer inspected NCI statistics and used the first-pass held-out comparison to calibrate the historical +8 bytes per logical array length convention. The scanner itself never reads characteristics. This is a calibrated reconstruction test, not independent validation on an unseen shot.',
                   reference_scoring=comparison['stats'],
                   native_reference=original['summary'], native_reconstruction=recovered['summary'],
                   native_descriptor_and_expanded_array_mismatches=mismatch,
                   target_summary=m['summary'],
                   target_native=json.loads((latest/'native-validation.json').read_text())['summary'],
                   limitation='No original NCI exists for 1000616005. Latest surviving records may have been superseded by an inline put or clear; metadata and inline values are unknown.')
    if args.consensus_donor:
        consensus = out/'1000616005-consensus'
        run('fill_inline_consensus.py', '--stage', latest, '--donor-a', args.consensus_donor,
            '--donor-b', source/'spectroscopy_1000616004', '--out', consensus)
        run('native_validate.py', '--stage', consensus)
        cm = json.loads((consensus/'manifest.json').read_text())
        cv = json.loads((consensus/'native-validation.json').read_text())
        original_target = json.loads((latest/'native-validation.json').read_text())
        by_node = {r['node']: r for r in cv['records']}
        if any(r != by_node.get(r['node']) for r in original_target['records']):
            raise RuntimeError('external record changed during inline fill')
        summary.update(inline_consensus=cm['inline_consensus']['stats'],
            unresolved_inline_values=len(cm['inline_consensus']['disagreements']),
            consensus_native=cv['summary'],external_records_unchanged_by_inline_fill=True)
        final = {str(f): digest(f.read_bytes()) for f in expected}
        if final != before:
            raise RuntimeError('SOURCE HASHES CHANGED during consensus fill')
        summary['source_hashes_after'] = final
        summary['limitation'] += ' Consensus inline values are donor inference; disagreements remain empty.'
    write_json(out/'experiment-summary.json', summary)
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()

#!/usr/bin/env python3
"""Fill matching adjacent-shot inline values in a NEW recovery candidate.

Matches by full tree path and usage, compares meaningful bytes, and translates
inline same-tree NID references through paths. All values are donor inference.
Does not copy timestamps, ownership, node state, or policy flags.
"""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import shutil
import struct

from nci_recover import FormatError, decode_nci, digest, tree_nodes, write_json


def inline_value(record, nodes):
    info = decode_nci(record)
    if info['kind'] != 'inline' or info['class'] != 1:
        return None
    size = info['length']-8
    if not 0 <= size <= 10:
        raise FormatError('unsupported inline value length')
    value = record[30:30+size]
    if info['dtype'] == 192:
        if size != 4:
            raise FormatError('invalid inline NID size')
        nid = struct.unpack('<I', value)[0]
        if nid >> 24 or nid >= len(nodes) or not nodes[nid]['linked']:
            raise FormatError('inline NID is not a valid same-tree reference')
        value = nodes[nid]['path']
    return info['dtype'], size, value


def load_donor(base):
    tree_path = Path(str(base)+'.tree')
    nci_path = Path(str(base)+'.characteristics')
    tree, nci = tree_path.read_bytes(), nci_path.read_bytes()
    nodes = tree_nodes(tree)
    if len(nci) != len(nodes)*42:
        raise FormatError(f'donor NCI size mismatch: {base}')
    by_path = {}
    for node in nodes:
        if node['linked']:
            if node['path'] in by_path:
                raise FormatError('ambiguous duplicate donor path')
            by_path[node['path']] = node
    return dict(nodes=nodes, nci=nci, by_path=by_path,
                source=dict(tree=str(tree_path.resolve()), characteristics=str(nci_path.resolve()),
                            tree_sha256=digest(tree), characteristics_sha256=digest(nci)))


def fill(stage, donor_a, donor_b, out):
    stage, out = Path(stage).resolve(), Path(out).resolve()
    if out.exists():
        raise FileExistsError(out)
    donors = [load_donor(Path(base).resolve()) for base in (donor_a, donor_b)]
    manifest = json.loads((stage/'manifest.json').read_text())
    target_nodes = tree_nodes(next(stage.glob('*.tree')).read_bytes())
    target_by_path = {n['path']: n['node'] for n in target_nodes if n['linked']}
    source_nci = next(stage.glob('*.characteristics'))
    output = bytearray(source_nci.read_bytes())
    if len(output) != len(target_nodes)*42:
        raise FormatError('target NCI size mismatch')
    provenance, disagreements = [], []
    selections = {r['node']: r for r in manifest['selections']}
    stats = Counter()
    for target in target_nodes:
        if not target['linked']:
            continue
        node, path = target['node'], target['path']
        rec = output[node*42:(node+1)*42]
        if decode_nci(rec)['kind'] != 'empty':
            continue  # never replace recovered external data
        donor_nodes = [d['by_path'].get(path) for d in donors]
        if not all(donor_nodes):
            continue
        records = [d['nci'][n['node']*42:(n['node']+1)*42] for d, n in zip(donors, donor_nodes)]
        if not any(decode_nci(r)['kind'] == 'inline' for r in records):
            continue
        values = [inline_value(r, d['nodes']) for r, d in zip(records, donors)]
        reason = None
        if any(n['usage'] != target['usage'] for n in donor_nodes):
            reason = 'usage_difference'
        elif values[0] is None or values[0] != values[1]:
            reason = 'inline_values_differ'
        if reason:
            disagreements.append(dict(node=node, path=path, reason=reason,
                donor_nodes=[n['node'] for n in donor_nodes],
                donor_values=[dict(dtype=v[0], bytes=v[1], value=v[2].hex() if isinstance(v[2], bytes) else v[2]) if v else None for v in values]))
            continue
        dtype, size, value = values[0]
        if dtype == 192:
            if value not in target_by_path:
                disagreements.append(dict(node=node, path=path, reason='NID_target_missing'))
                continue
            value = struct.pack('<I', target_by_path[value])
        canonical = bytearray(42)
        struct.pack_into('<I', canonical, 0, 0x4000 if dtype == 192 else 0x2000 if dtype == 193 else 0)
        canonical[4] = 1
        canonical[18], canonical[19] = 1, dtype
        struct.pack_into('<I', canonical, 20, size+8)
        canonical[29] = size
        canonical[30:30+size] = value
        output[node*42:(node+1)*42] = canonical
        expected = struct.pack('<HBBI', size, dtype, 1, 8)+value
        entry = dict(node=node, path=path, status='inferred_inline_consensus',
                     donor_nodes=[n['node'] for n in donor_nodes], dtype=dtype,
                     meaningful_value_hex=value.hex(), inferred_serialized_sha256=digest(expected))
        provenance.append(entry)
        selections[node].update(entry)
        stats['filled_inline_values'] += 1
        stats['donor_node_numbers_differ'] += donor_nodes[0]['node'] != donor_nodes[1]['node']
    manifest['inline_consensus'] = dict(donors=[d['source'] for d in donors],
        assumptions='Agreement in adjacent shots is evidence, not proof of the missing shot value. Metadata is not copied.',
        stats=dict(stats), provenance=provenance, disagreements=disagreements)
    manifest['summary']['selection_statuses'] = dict(Counter(r['status'] for r in manifest['selections']))
    out.mkdir(parents=True)
    for extension in ('tree', 'datafile'):
        f = next(stage.glob('*.'+extension))
        shutil.copyfile(f, out/f.name)
    (out/source_nci.name).write_bytes(output)
    write_json(out/'manifest.json', manifest)
    write_json(out/'inline-disagreements.json', disagreements)
    with (out/'inline-disagreements.csv').open('w', newline='') as f:
        writer = csv.DictWriter(f, ['node', 'path', 'reason', 'donor_nodes', 'donor_values'])
        writer.writeheader()
        writer.writerows(disagreements)
    return dict(output=str(out), **stats, unresolved_inline_values=len(disagreements))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--stage', required=True)
    p.add_argument('--donor-a', required=True, help='basename without extension')
    p.add_argument('--donor-b', required=True, help='basename without extension')
    p.add_argument('--out', required=True)
    args = p.parse_args()
    print(json.dumps(fill(args.stage, args.donor_a, args.donor_b, args.out), indent=2))


if __name__ == '__main__':
    main()

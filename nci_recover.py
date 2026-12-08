#!/usr/bin/env python3
"""Read-only scanner for standard MDSplus datafile headers and fragment chains.

Reconstructs an EXTERNAL-RECORD-ONLY characteristics file. It cannot establish
whether orphaned records were current, or recover inline values/metadata.
No input characteristics file is opened by the scan command.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import shutil
import struct

HEADER = struct.Struct('<HI6s')
NCI_SIZE = 42
MAX_PHYSICAL_LENGTH = 32765


class FormatError(ValueError):
    pass


def digest(data):
    return hashlib.sha256(data).hexdigest()


def rfa_to_offset(rfa):
    block, byte = struct.unpack('<IH', rfa)
    if not block or byte > 511:
        raise FormatError(f'invalid RFA {rfa.hex()}')
    return (block - 1) * 512 + byte


def offset_to_rfa(offset):
    if offset < 0 or offset // 512 >= 0xffffffff:
        raise FormatError('RFA offset out of range')
    return struct.pack('<IH', offset // 512 + 1, offset % 512)


def tree_nodes(data):
    if len(data) < 512 or data[0] != 1:
        raise FormatError('unsupported tree header')
    count = struct.unpack_from('<I', data, 20)[0]
    if count == 0 or 512 + count * 36 > len(data):
        raise FormatError('invalid tree node count')
    nodes = []
    for n in range(count):
        p = 512 + n * 36
        name = data[p:p+12].decode('ascii', errors='replace').rstrip(' \0')
        parent, member, brother, child = struct.unpack_from('<4i', data, p+12)
        links = {}
        for key, rel in zip(('parent', 'member', 'brother', 'child'),
                            (parent, member, brother, child)):
            if rel and (rel % 36 or not 0 <= n + rel // 36 < count):
                raise FormatError(f'invalid tree {key} at node {n}')
            links[key] = n + rel // 36 if rel else None
        nodes.append(dict(node=n, name=name, usage=data[p+28], **links))
    visited = set()

    def visit(n, path):
        if n in visited:
            raise FormatError(f'tree hierarchy cycle at {n}')
        visited.add(n)
        nodes[n]['path'] = path
        for kind, sep in (('child', '.'), ('member', ':')):
            nxt = nodes[n][kind]
            siblings = set()
            while nxt is not None:
                if nxt in siblings:
                    raise FormatError('tree sibling cycle')
                siblings.add(nxt)
                visit(nxt, path + sep + nodes[nxt]['name'])
                nxt = nodes[nxt]['brother']

    visit(0, '\\TOP')
    for node in nodes:
        node.setdefault('path', f'<unlinked:{node["node"]}:{node["name"]}>')
        node['linked'] = node['node'] in visited
    return nodes


def physical_records(data, node_count, padding):
    records = {}
    p = 0
    while p < len(data):
        if len(data) - p < 12:
            raise FormatError(f'truncated header at {p}')
        length, node, link = HEADER.unpack_from(data, p)
        if not 10 < length <= MAX_PHYSICAL_LENGTH:
            raise FormatError(f'invalid record length {length} at {p}')
        end = p + length + 2
        if end > len(data) or node >= node_count:
            raise FormatError(f'truncated record or invalid node {node} at {p}')
        target = rfa_to_offset(link) if any(link) else None
        records[p] = dict(node=node, offset=p, end=end, link=target,
                          payload_start=p+12, payload_length=length-10)
        p = end
        if padding == 'even' and p % 2:
            # RMS alignment bytes are not guaranteed to be initialized to zero.
            if p >= len(data):
                raise FormatError(f'missing alignment byte at {p}')
            p += 1
    for rec in records.values():
        target = rec['link']
        if target is not None:
            if target not in records:
                raise FormatError(f'link at {rec["offset"]} is not a header: {target}')
            if records[target]['node'] != rec['node']:
                raise FormatError('fragment links cross node numbers')
    return records


def parse_descriptor(data, array_header_bytes=16):
    """Bounds-check serialized descriptors; do not execute stored expressions.

    logical_length_32 follows PointerToOffset's historical 32-bit descriptor
    accounting. CLASS_CA counts its expanded array size, not its encoding.
    array_header_bytes=24 is a separately calibrated historical length model;
    it changes NCI length accounting, never the on-disk descriptor layout.
    """
    seen = set()
    features = Counter()
    references = 0

    def require(pos, length):
        if length < 0 or pos < 0 or pos + length > len(data):
            raise FormatError(f'descriptor outside record at {pos}+{length}')

    def parse(pos, depth=0):
        nonlocal references
        if depth > 128 or pos in seen or len(seen) > 100000:
            raise FormatError('descriptor cycle or complexity limit')
        seen.add(pos)
        require(pos, 4)
        if data[pos:pos+4] == b'\0'*4:
            return pos+4, 0
        require(pos, 8)
        length, dtype, cls, pointer = struct.unpack_from('<HBBI', data, pos)
        features[f'class_{cls}'] += 1
        if dtype == 192:
            references |= 0x4000
        elif dtype == 193:
            references |= 0x2000
        if cls in (1, 2):
            if pointer != 8:
                raise FormatError('invalid scalar payload offset')
            require(pos+8, length)
            return pos+8+length, 8+length
        if cls in (192, 193):
            require(pos, 12)
            size = struct.unpack_from('<I', data, pos+8)[0]
            if pointer != 12:
                raise FormatError('invalid extended scalar offset')
            require(pos+12, size)
            return pos+12+size, 12+size
        if cls == 194:
            require(pos, 12)
            ndesc = data[pos+8]
            head = 12 + 4*ndesc
            require(pos, head+length)
            if pointer != (head if length else 0):
                raise FormatError('invalid record value offset')
            end, logical = pos+head+length, head+length
            for j in range(ndesc):
                rel = struct.unpack_from('<I', data, pos+12+j*4)[0]
                if rel:
                    if pos+rel != end:
                        raise FormatError('noncanonical child descriptor offset')
                    end, child_length = parse(end, depth+1)
                    logical += child_length
            return end, logical
        if cls in (4, 195, 196):
            require(pos, 16)
            flags, dims = data[pos+10:pos+12]
            size = struct.unpack_from('<I', data, pos+12)[0]
            if dims > 8 or flags & 0x80 and not flags & 0x40:
                raise FormatError('invalid array dimensions or flags')
            head = 16 + (4+4*dims if flags & 0x40 else 0) + (8*dims if flags & 0x80 else 0)
            require(pos, head)
            if size > 1024**3:
                raise FormatError('expanded array exceeds supported 1 GiB limit')
            end = pos+head
            if cls == 4:
                if pointer != head:
                    raise FormatError('invalid array payload offset')
                require(end, size)
                return end+size, head+size+array_header_bytes-16
            if cls == 195:
                if pointer:
                    if pointer != head:
                        raise FormatError('invalid compressed descriptor offset')
                    end, _ = parse(end, depth+1)
                    features['compressed_arrays'] += 1
                    return end, head+size+array_header_bytes-16
                return end, 0  # shape descriptor inside DECOMPRESS
            # APD contains a table of 32-bit offsets, followed by descriptors.
            if length != 4 or size % 4 or pointer != head:
                raise FormatError('unsupported APD layout')
            require(end, size)
            table = end
            end += size
            logical = head+size+array_header_bytes-16
            for j in range(size//4):
                rel = struct.unpack_from('<I', data, table+4*j)[0]
                if rel and pos+rel != end:
                    raise FormatError('invalid APD descriptor offset')
                child_end, child_len = parse(end, depth+1)
                if not rel and child_len:
                    raise FormatError('nonempty APD null descriptor')
                end = child_end
                logical += child_len
            return end, logical
        raise FormatError(f'unsupported descriptor class {cls}')

    end, logical = parse(0)
    if end != len(data):
        raise FormatError(f'{len(data)-end} trailing descriptor bytes')
    return dict(dtype=data[2], **{'class': data[3]}, logical_length_32=logical,
                reference_flags=references, features=dict(features))


def chain_payload(data, fragments):
    return b''.join(data[p+12:p+HEADER.unpack_from(data, p)[0]+2] for p in fragments)


def scan(tree, data, padding='auto', array_header_bytes=16):
    nodes = tree_nodes(tree)
    attempts = {}
    for mode in (('none', 'even') if padding == 'auto' else (padding,)):
        try:
            attempts[mode] = physical_records(data, len(nodes), mode)
        except FormatError as exc:
            attempts[mode] = str(exc)
    valid = [(m, r) for m, r in attempts.items() if isinstance(r, dict)]
    if len(valid) == 2 and list(valid[0][1]) == list(valid[1][1]):
        valid = valid[:1]
    if len(valid) != 1:
        details = {m: (f'{len(r)} records' if isinstance(r, dict) else r)
                   for m, r in attempts.items()}
        raise FormatError(f'cannot choose a complete, unambiguous physical layout: {details}')
    mode, records = valid[0]
    referenced = {r['link'] for r in records.values() if r['link'] is not None}
    roots = sorted(set(records)-referenced)
    candidates, visited = [], set()
    for root in roots:
        p, fragments, local_seen = root, [], set()
        while p is not None:
            if p in local_seen:
                raise FormatError('fragment chain cycle')
            local_seen.add(p)
            fragments.append(p)
            p = records[p]['link']
        if visited & local_seen:
            raise FormatError('fragment shared by multiple logical records')
        visited |= local_seen
        node = records[root]['node']
        payload = chain_payload(data, fragments)
        candidate = dict(node=node, path=nodes[node]['path'], head_offset=root,
                         rfa=offset_to_rfa(root).hex(), fragments=fragments,
                         physical_first_offset=min(fragments), physical_last_offset=max(fragments),
                         record_length=len(payload), sha256=digest(payload))
        try:
            candidate.update(parse_descriptor(payload, array_header_bytes))
            candidate['descriptor_valid'] = True
        except FormatError as exc:
            candidate.update(descriptor_valid=False, error=str(exc))
        candidates.append(candidate)
    if visited != set(records):
        raise FormatError('unrooted fragment cycle')
    ordered = sorted(candidates, key=lambda c: c['physical_last_offset'])
    for rank, candidate in enumerate(ordered):
        candidate['write_order_rank'] = rank
    physical_nodes = [r['node'] for r in records.values()]
    return dict(nodes=nodes, padding=mode, physical_fragments=len(records),
                physical_node_descents=sum(a > b for a, b in zip(physical_nodes, physical_nodes[1:])),
                nonzero_alignment_bytes=sum(data[r['end']] != 0 for r in records.values()
                    if mode == 'even' and r['end'] % 2),
                bytes_accounted_for=len(data), candidates=candidates)


def reconstruct(result, policy='unique'):
    groups = defaultdict(list)
    for candidate in result['candidates']:
        groups[candidate['node']].append(candidate)
    output = bytearray(len(result['nodes'])*42)
    selections = []
    for node in result['nodes']:
        group = groups[node['node']]
        valid = [c for c in group if c['descriptor_valid']]
        hashes = {c['sha256'] for c in valid}
        selected = None
        if node['linked'] and valid and len(valid) == len(group):
            if len(hashes) == 1 or policy == 'latest':
                selected = max(valid, key=lambda c: max(c['fragments']))
        row = dict(node=node['node'], path=node['path'], candidate_count=len(group),
                   distinct_valid_payloads=len(hashes), selected_head=None,
                   status='no_external_candidate' if not group else 'unresolved')
        if selected:
            row.update(selected_head=selected['head_offset'], sha256=selected['sha256'],
                       status='unique_payload' if len(hashes) == 1 else 'latest_hypothesis')
            rec = bytearray(42)
            struct.pack_into('<I', rec, 0, selected['reference_flags'])
            # flags2=0: use linked reader for both compact and RMS-padded records.
            rec[18], rec[19] = selected['class'], selected['dtype']
            struct.pack_into('<I', rec, 20, selected['logical_length_32'])
            rec[31:37] = offset_to_rfa(selected['head_offset'])
            struct.pack_into('<I', rec, 37, selected['record_length'])
            output[node['node']*42:(node['node']+1)*42] = rec
        selections.append(row)
    return bytes(output), selections


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2)+'\n')


def run_scan(args):
    tree_path, data_path = Path(args.tree).resolve(), Path(args.datafile).resolve()
    if tree_path.stem != data_path.stem:
        raise FormatError('tree and datafile basenames differ')
    out = Path(args.out).resolve()
    # A new directory prevents accidental overwriting of evidence or old results.
    if out.exists():
        raise FileExistsError(f'output already exists: {out}')
    tree, data = tree_path.read_bytes(), data_path.read_bytes()
    result = scan(tree, data, args.padding, args.array_header_bytes)
    nci, selections = reconstruct(result, args.policy)
    manifest = dict(format_version=1, tree_source=str(tree_path), datafile_source=str(data_path),
                    tree_sha256=digest(tree), datafile_sha256=digest(data), policy=args.policy,
                    selection_warning='External records may be obsolete even if unique. Inline data, state, timestamps, ownership and policy flags are unknown.',
                    logical_length_convention=f'32-bit descriptors, {args.array_header_bytes}-byte logical array header', **result,
                    selections=selections)
    manifest['summary'] = dict(nodes=len(result['nodes']),
        physical_fragments=result['physical_fragments'], candidates=len(result['candidates']),
        invalid_descriptors=sum(not c['descriptor_valid'] for c in result['candidates']),
        nodes_with_candidates=len({c['node'] for c in result['candidates']}),
        selection_statuses=dict(Counter(r['status'] for r in selections)))
    # Only tree/data are staged: the input characteristics is never consulted.
    out.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(tree_path, out/tree_path.name)
    shutil.copyfile(data_path, out/data_path.name)
    (out/(tree_path.stem+'.characteristics')).write_bytes(nci)
    write_json(out/'manifest.json', manifest)
    print(json.dumps(dict(output=str(out), padding=result['padding'], **manifest['summary']), indent=2))


def decode_nci(rec):
    length = struct.unpack_from('<I', rec, 20)[0]
    return dict(flags=struct.unpack_from('<I', rec)[0], flags2=rec[4],
                time_inserted=struct.unpack_from('<Q', rec, 6)[0],
                **{'class': rec[18]}, dtype=rec[19], length=length,
                kind='empty' if not length else 'inline' if rec[4]&1 else 'external',
                rfa=rec[31:37].hex(), record_length=struct.unpack_from('<I', rec, 37)[0])


def run_score(args):
    stage = Path(args.stage)
    manifest = json.loads((stage/'manifest.json').read_text())
    nci_path = next(stage.glob('*.characteristics'))
    predicted, truth = nci_path.read_bytes(), Path(args.truth).read_bytes()
    if len(truth) != len(predicted):
        raise FormatError('held-out NCI size differs from tree node count')
    by_head = {c['head_offset']: c for c in manifest['candidates']}
    stats = Counter(false_external_selections=0)
    differences = []
    for row in manifest['selections']:
        node = row['node']
        original = decode_nci(truth[node*42:(node+1)*42])
        recovered = decode_nci(predicted[node*42:(node+1)*42])
        stats['original_'+original['kind']] += 1
        if original['kind'] == 'external':
            for field in ('class', 'dtype', 'length', 'rfa', 'record_length'):
                if original[field] == recovered[field]:
                    stats[field+'_matches'] += 1
            if recovered['kind'] != 'external':
                differences.append(dict(node=node, path=row['path'], reason='missing_selection'))
                continue
            fields = ('class', 'dtype', 'length', 'rfa', 'record_length')
            mismatch = [field for field in fields if original[field] != recovered[field]]
            if mismatch:
                differences.append(dict(node=node, path=row['path'], fields=mismatch,
                                        original=original, recovered=recovered))
            head = rfa_to_offset(bytes.fromhex(original['rfa']))
            candidate = by_head.get(head)
            if candidate and candidate['sha256'] == row.get('sha256'):
                stats['payload_hash_matches'] += 1
            if not mismatch:
                stats['all_external_fields_match'] += 1
        elif recovered['kind'] == 'external':
            stats['false_external_selections'] += 1
            differences.append(dict(node=node, path=row['path'], reason='orphan_selected', original_kind=original['kind']))
    report = dict(truth=str(Path(args.truth).resolve()), stats=dict(stats), differences=differences,
                  note='This scores only after reconstruction. Inline values and original metadata cannot be inferred from these two input files alone.')
    write_json(stage/'comparison.json', report)
    print(json.dumps(dict(stats=report['stats'], differences=len(differences)), indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    p = commands.add_parser('scan')
    p.add_argument('--tree', required=True)
    p.add_argument('--datafile', required=True)
    p.add_argument('--out', required=True)
    p.add_argument('--padding', choices=('auto', 'none', 'even'), default='auto')
    p.add_argument('--policy', choices=('unique', 'latest'), default='unique')
    p.add_argument('--array-header-bytes', type=int, choices=(16, 24), default=16,
                   help='logical NCI length accounting; 24 matches the supplied spectroscopy reference')
    p.set_defaults(func=run_scan)
    p = commands.add_parser('score')
    p.add_argument('--stage', required=True)
    p.add_argument('--truth', required=True)
    p.set_defaults(func=run_score)
    args = parser.parse_args()
    try:
        args.func(args)
    except (FormatError, OSError) as exc:
        parser.exit(1, f'error: {exc}\n')


if __name__ == '__main__':
    main()

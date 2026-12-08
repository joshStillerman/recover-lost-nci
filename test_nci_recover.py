import struct
import unittest
import tempfile
import json
from pathlib import Path

from nci_recover import (FormatError, offset_to_rfa, rfa_to_offset,
    physical_records, parse_descriptor, scan, reconstruct)
from fill_inline_consensus import inline_value, fill


def tree():
    data = bytearray(1024)
    data[0] = 1
    struct.pack_into('<I', data, 20, 2)
    data[512:524] = b'TOP         '
    struct.pack_into('<i', data, 532, 0)  # brother
    struct.pack_into('<i', data, 536, 36)  # child
    data[548:560] = b'A           '
    struct.pack_into('<i', data, 560, -36)  # parent
    data[576] = 5
    return bytes(data)


def scalar(value=b'abc'):
    return struct.pack('<HBBI', len(value), 14, 1, 8)+value


def fragment(payload, link=None, node=1):
    return struct.pack('<HI6s', len(payload)+10, node,
                       b'\0'*6 if link is None else offset_to_rfa(link))+payload


class ScannerTests(unittest.TestCase):
    def test_rfa_block_edges(self):
        for offset in (0, 1, 511, 512, 513, 2**32+17):
            self.assertEqual(rfa_to_offset(offset_to_rfa(offset)), offset)
        with self.assertRaises(FormatError):
            rfa_to_offset(b'\0'*6)

    def test_reverse_fragments_and_rms_padding(self):
        payload = scalar(b'abcdefghijk')
        # Tail first on disk, head second, with a nonzero RMS pad byte.
        tail = fragment(payload[8:])
        pad = b'\xff' if len(tail)%2 else b''
        data = tail+pad+fragment(payload[:8], 0)
        if len(data)%2:
            data += b'\xee'
        result = scan(tree(), data)
        candidate = result['candidates'][0]
        self.assertEqual(result['padding'], 'even')
        self.assertEqual(candidate['head_offset'], len(tail)+len(pad))
        self.assertEqual(candidate['record_length'], len(payload))
        output, _ = reconstruct(result)
        self.assertEqual(rfa_to_offset(output[73:79]), len(tail)+len(pad))

    def test_multiple_revisions_are_not_silently_selected(self):
        result = scan(tree(), fragment(scalar(b'old'))+fragment(scalar(b'new')))
        strict, rows = reconstruct(result)
        self.assertEqual(rows[1]['status'], 'unresolved')
        self.assertFalse(any(strict))
        latest, rows = reconstruct(result, 'latest')
        self.assertEqual(rows[1]['status'], 'latest_hypothesis')
        self.assertEqual(struct.unpack_from('<I', latest, 62)[0], 11)

    def test_corruption_truncation_and_dangling_links(self):
        good = fragment(scalar())
        for broken in (good[:-1], fragment(scalar(), 999), good+b'garbage'):
            with self.assertRaises(FormatError):
                scan(tree(), broken)
        bad_offset = bytearray(scalar())
        struct.pack_into('<I', bad_offset, 4, 9999)
        with self.assertRaises(FormatError):
            parse_descriptor(bad_offset)

    def test_compressed_array_logical_length_ignores_encoding(self):
        # A CA -> DECOMPRESS-like record -> scalar; parser never evaluates it.
        ca = struct.pack('<HBBI4BI', 2, 7, 195, 16, 0, 0, 0x20, 1, 2000)
        rec = struct.pack('<HBBIB3xI', 0, 199, 194, 0, 1, 16)+scalar()
        parsed = parse_descriptor(ca+rec)
        self.assertEqual(parsed['logical_length_32'], 2016)
        self.assertEqual(parse_descriptor(ca+rec, 24)['logical_length_32'], 2024)

    def test_inline_comparison_ignores_padding_and_metadata(self):
        a = bytearray(42)
        a[4], a[18], a[19] = 1, 1, 8
        struct.pack_into('<I', a, 20, 12)
        struct.pack_into('<i', a, 30, 17)
        b = bytearray(a)
        b[6:14] = b'\xff'*8  # timestamp
        b[34:42] = b'\xee'*8  # unused payload/padding
        self.assertEqual(inline_value(a, []), inline_value(b, []))

    def test_inline_nids_compare_by_referenced_path(self):
        a = bytearray(42)
        a[4], a[18], a[19] = 1, 1, 192
        struct.pack_into('<I', a, 20, 12)
        struct.pack_into('<I', a, 30, 1)
        b = bytearray(a)
        struct.pack_into('<I', b, 30, 2)
        nodes_a = [{}, {'path': '\\TOP:A', 'linked': True}]
        nodes_b = [{}, {}, {'path': '\\TOP:A', 'linked': True}]
        self.assertEqual(inline_value(a, nodes_a), inline_value(b, nodes_b))

    def test_consensus_fill_and_disagreement(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stage = root/'stage'
            stage.mkdir()
            (stage/'t_5.tree').write_bytes(tree())
            (stage/'t_5.datafile').write_bytes(b'')
            (stage/'t_5.characteristics').write_bytes(b'\0'*84)
            (stage/'manifest.json').write_text(json.dumps(dict(summary={}, selections=[
                dict(node=n, selected_head=None, status='no_external_candidate') for n in range(2)])))
            a = bytearray(84)
            a[46], a[60], a[61] = 1, 1, 8
            struct.pack_into('<I', a, 62, 12)
            struct.pack_into('<i', a, 72, 17)
            for name in ('a', 'b'):
                (root/(name+'.tree')).write_bytes(tree())
                (root/(name+'.characteristics')).write_bytes(a)
            result = fill(stage, root/'a', root/'b', root/'filled')
            self.assertEqual(result['filled_inline_values'], 1)
            output = (root/'filled/t_5.characteristics').read_bytes()
            self.assertEqual(struct.unpack_from('<i', output, 72)[0], 17)
            self.assertFalse(any(output[48:60]))  # no invented date or owner
            struct.pack_into('<i', a, 72, 18)
            (root/'b.characteristics').write_bytes(a)
            result = fill(stage, root/'a', root/'b', root/'different')
            self.assertEqual(result['unresolved_inline_values'], 1)
            self.assertFalse(any((root/'different/t_5.characteristics').read_bytes()))


if __name__ == '__main__':
    unittest.main()

"""Identify changing small records likely written by post-shot computation.

Insertion times belong to each INTACT DONOR. They do not recover the missing
target NCI's timestamps. The earliest populated digitizer INPUT_n signal write
is an acquisition-time proxy, not the trigger time. Compare integer VMS ticks;
printed dates deliberately carry no assumed timezone.
"""
from datetime import datetime, timedelta
import re

from nci_recover import decode_nci

POLICY = 'changing-inline-after-digitizer-write-v1'
WITHHELD = 'withheld_postshot_computed'
TICKS_PER_SECOND = 10_000_000
EPOCH = datetime(1858, 11, 17)


def encoded_time(ticks):
    if not 0 < ticks < 2**63:
        return None
    try:
        return (EPOCH + timedelta(microseconds=ticks // 10)).isoformat()
    except OverflowError:
        return None


def acquisition_references(donors):
    """Keep each donor's reference and all candidate timestamps for auditing.

    A channel with the identical timestamp in another shot at the same path
    may contain stale/copied data, so it is excluded from the time estimate.
    No expressions, native tree opens, or external lookups are performed.
    """
    channels = {}
    occurrences = {}
    for donor in donors:
        shot = donor['shot']
        rows = []
        for node in donor['by_path'].values():
            name = node.get('name') or re.split(r'[.:]', node['path'])[-1]
            if node['usage'] != 6 or not re.fullmatch(r'INPUT_\d+', name, re.I):
                continue
            record = donor['nci'][node['node'] * 42:(node['node'] + 1) * 42]
            info = decode_nci(record)
            ticks = info['time_inserted']
            if info['kind'] != 'external' or info['flags2'] & (2 | 8 | 16) or encoded_time(ticks) is None:
                continue
            row = dict(node=node['node'], path=node['path'], time_inserted_ticks=ticks,
                       encoded_time=encoded_time(ticks))
            rows.append(row)
            occurrences.setdefault((node['path'], ticks), set()).add(shot)
        channels[shot] = sorted(rows, key=lambda row: (row['time_inserted_ticks'], row['path']))
    references = {}
    for shot, rows in channels.items():
        usable = [row for row in rows if len(occurrences[(row['path'], row['time_inserted_ticks'])]) == 1]
        excluded = [dict(row, reason='identical timestamp at this path in another donor shot')
                    for row in rows if len(occurrences[(row['path'], row['time_inserted_ticks'])]) > 1]
        reference = dict(shot=shot, policy=POLICY, status='available' if usable else 'unavailable',
                         method='earliest populated external INPUT_n signal insertion time',
                         candidates=usable, excluded_reused_timestamps=excluded,
                         caveat='Digitizer write time is a proxy for acquisition, not a recovered trigger time; late writes may also be measurements or readbacks.')
        if usable:
            reference.update(anchor=usable[0], candidate_count=len(usable),
                             latest_candidate=usable[-1],
                             candidate_span_seconds=(usable[-1]['time_inserted_ticks'] - usable[0]['time_inserted_ticks']) / TICKS_PER_SECOND)
        else:
            reference['reason'] = 'No populated INPUT_n signal with a usable nonzero insertion time remains.'
        references[shot] = reference
    return references


def inline_timing(path, usage, donors, references):
    evidence = []
    for donor in donors:
        node = donor['by_path'].get(path)
        if not node or node['usage'] != usage:
            continue
        info = decode_nci(donor['nci'][node['node'] * 42:(node['node'] + 1) * 42])
        if info['kind'] != 'inline':
            continue
        ticks = info['time_inserted']
        ref = references[donor['shot']]
        item = dict(donor=donor['shot'], node=node['node'],
                    time_inserted_ticks=ticks, encoded_time=encoded_time(ticks),
                    acquisition_reference_status=ref['status'], postshot=None)
        if item['encoded_time'] is None:
            item['reason'] = 'Small record insertion timestamp is zero or invalid.'
        elif ref['status'] != 'available':
            item['reason'] = ref['reason']
        else:
            anchor = ref['anchor']
            item.update(acquisition_anchor=anchor,
                        seconds_after_acquisition_proxy=(ticks - anchor['time_inserted_ticks']) / TICKS_PER_SECOND,
                        postshot=ticks > anchor['time_inserted_ticks'])
        evidence.append(item)
    return evidence

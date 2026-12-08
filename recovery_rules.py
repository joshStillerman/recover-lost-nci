"""Conservative, data-backed inline inference rules; no expression execution."""
import math
import struct

from fill_inline_consensus import inline_value


def f32(value):
    return struct.unpack('<f', struct.pack('<f', value))[0]


def numeric_vector(blob, offset):
    length, dtype, cls, _ = struct.unpack_from('<HBBI', blob, offset)
    if cls != 4 or length != 4 or dtype not in (10, 52):
        return None
    flags, dims = blob[offset+10:offset+12]
    size = struct.unpack_from('<I', blob, offset+12)[0]
    if dims != 1 or size % 4 or size > 1000000:
        return None
    header = 16 + (4+4*dims if flags&64 else 0) + (8*dims if flags&128 else 0)
    raw = blob[offset+header:offset+header+size]
    if dtype == 52:
        values = list(struct.unpack('<'+'f'*(size//4), raw))
    else:
        values = []
        for pos in range(0, size, 4):
            first, last = struct.unpack_from('<HH', raw, pos)
            exponent = (first>>7)&255
            if not exponent:
                if first&32768 or last or first&127:
                    return None  # reserved/invalid operand, not a usable time
                value = 0.
            else:
                value = math.ldexp((1<<23)|((first&127)<<16)|last, exponent-152)
                if first&32768:
                    value = -value
            values.append(value)
    return values if all(math.isfinite(v) for v in values) else None


def children(blob, offset):
    if blob[offset+3] != 194:
        return []
    count = blob[offset+8]
    return [offset+rel if rel else None for rel in struct.unpack_from('<'+'I'*count, blob, offset+12)]


def array_shapes(blob, offset):
    if offset is None:
        return []
    cls = blob[offset+3]
    if cls in (4, 195):
        flags, dims = blob[offset+10:offset+12]
        if flags&64:
            return [list(struct.unpack_from('<'+'i'*dims, blob, offset+20))]
        return []
    return [shape for child in children(blob, offset) for shape in array_shapes(blob, child)]


def time_axis(blob):
    if not blob or blob[2:4] != bytes([195, 194]):
        return None
    root = children(blob, 0)
    shapes = array_shapes(blob, root[0])
    if not shapes or len(shapes[0]) != 3:
        return None
    frames = shapes[0][0]
    candidates = []

    def visit(offset):
        if offset is None:
            return
        values = numeric_vector(blob, offset)
        if values is not None:
            if len(values) == frames and len(values) >= 3:
                candidates.append(values)
            return
        if blob[offset+3] == 194:
            for child in children(blob, offset):
                visit(child)

    for dimension in root[2:]:
        visit(dimension)
    return candidates[0] if len(candidates) == 1 else None


def fit_interval(times):
    n = len(times)
    mean_i, mean_t = (n-1)/2, sum(times)/n
    slope = sum((i-mean_i)*(t-mean_t) for i,t in enumerate(times))/sum((i-mean_i)**2 for i in range(n))
    if not 0 < slope < 1e6:
        return None
    bits = struct.unpack('<I', struct.pack('<f', slope))[0]
    choices = []
    for candidate_bits in range(max(1,bits-32), bits+33):
        dt = struct.unpack('<f', struct.pack('<I', candidate_bits))[0]
        predicted = [f32(times[0]+f32(i*dt)) for i in range(n)]
        error = max(abs(a-b) for a,b in zip(predicted,times))
        matches = sum(a==b for a,b in zip(predicted,times))
        choices.append((-matches, error, abs(dt-slope), dt))
    best = min(choices)
    tolerance = max(1e-7, max(abs(t) for t in times)*2e-7)
    if -best[0] < .6*n or best[1] > tolerance:
        return None
    return dict(interval=best[3], maximum_residual=best[1], samples=n,
                exact_samples=-best[0], least_squares_interval=slope,
                original_inline_bits_guaranteed=False)


def chromex_inferences(target_records, donors):
    """Apply only where surviving records and intact donor checks support it.

    Donors supply current external payloads and path-indexed original NCI rows.
    No numerical array decompression or external function evaluation is needed.
    """
    root = '\\TOP.CHROMEX'
    analysis = root+'.ANALYSIS:ANAL_SPECTRA'
    start_path, delta_path = root+'.CAMAC:TIME_START', root+'.CAMAC:DELTA_TIME'
    result = {}
    checks = []
    for donor in donors:
        times = time_axis(donor['records'].get(analysis))
        node = donor['by_path'].get(start_path)
        if times and node:
            rec = donor['nci'][node['node']*42:(node['node']+1)*42]
            semantic = inline_value(rec, donor['nodes'])
            if semantic and semantic[0] == 52 and semantic[1] == 4:
                stored = struct.unpack('<f', semantic[2])[0]
                checks.append(dict(shot=donor['shot'], first_sample_matches=times[0]==stored))
    times = time_axis(target_records.get(analysis))
    if times and checks and all(c['first_sample_matches'] for c in checks):
        result[start_path] = dict(dtype=52, value=struct.pack('<f',times[0]),
            status='inferred_saved_time_axis', rationale='First sample of saved ANAL_SPECTRA time dimension; this relation matches intact donors.',
            evidence=dict(donor_checks=checks, value=times[0]))
        fit = fit_interval(times)
        if fit:
            result[delta_path] = dict(dtype=52, value=struct.pack('<f',fit['interval']),
                status='inferred_saved_time_axis', rationale='Best nearby float32 interval reproducing the saved time dimension within rounding tolerance; original inline bits not guaranteed.',
                evidence=fit)
    calibration_path, center_path = root+'.CALIBRATION:LAMBDA_TRUE', root+'.SETTINGS:LAMBDA_CTR'
    calibration = target_records.get(calibration_path)
    matching = []
    if calibration:
        for donor in donors:
            node = donor['by_path'].get(center_path)
            if node and donor['records'].get(calibration_path) == calibration:
                rec = donor['nci'][node['node']*42:(node['node']+1)*42]
                semantic = inline_value(rec, donor['nodes'])
                if semantic and isinstance(semantic[2],bytes):
                    matching.append((donor['shot'],semantic))
    if matching and len({value for _,value in matching}) == 1:
        dtype,_,value = matching[0][1]
        result[center_path] = dict(dtype=dtype,value=value,status='inferred_matching_calibration',
            rationale='Saved wavelength calibration payload exactly matches intact donor(s); their centre setting agrees. Supports the setting without proving its original bytes.',
            evidence=dict(matching_donors=[shot for shot,_ in matching]))
    return result

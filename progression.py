"""Qualify local linear progressions before proposing numeric interpolation.

Only floating-point inline scalars are eligible. Target must be bracketed, at
least one further point must corroborate the local slope, and excluded ranges
must be separated by a sharp change rather than a convenient discarded outlier.
"""
import math
import struct

from fill_inline_consensus import inline_value

POLICY='local-linear-regimes-v1'


def decode_float(dtype,raw):
    if dtype==52 and len(raw)==4:
        value=struct.unpack('<f',raw)[0]
    elif dtype==53 and len(raw)==8:
        value=struct.unpack('<d',raw)[0]
    elif dtype==10 and len(raw)==4:
        first,last=struct.unpack('<HH',raw);exponent=(first>>7)&255
        if not exponent:
            if first or last:
                return None
            value=0.
        else:
            value=math.ldexp((1<<23)|((first&127)<<16)|last,exponent-152)
            if first&32768:value=-value
    else:
        return None
    return value if math.isfinite(value) else None


def encode_float(dtype,value):
    if not math.isfinite(value):
        raise ValueError('nonfinite interpolation')
    if dtype==53:return struct.pack('<d',value)
    if dtype==52:return struct.pack('<f',value)
    if dtype!=10:raise ValueError('unsupported interpolation dtype')
    if value==0:return b'\0'*4
    fraction,exponent=math.frexp(abs(value))
    significand=round(fraction*2**24)
    if significand==2**24:
        significand//=2;exponent+=1
    exponent+=128
    if not 1<=exponent<=255:
        raise ValueError('VAX F result outside normal range')
    fraction=significand&0x7fffff
    first=(0x8000 if value<0 else 0)|(exponent<<7)|(fraction>>16)
    return struct.pack('<HH',first,fraction&0xffff)


def precision(value,dtype):
    if dtype==53:return math.ulp(value)
    if dtype==10:return math.ldexp(1.,math.frexp(value)[1]-24) if value else math.ldexp(1.,-151)
    bits=struct.unpack('<I',struct.pack('<f',value))[0]
    exponent=(bits>>23)&255
    return math.ldexp(1.,exponent-150) if exponent else math.ldexp(1.,-149)


def fit_progression(samples,target,dtype):
    """Return estimate/evidence or a reason for refusing to interpolate.

    Tolerances: slopes within 5% (allowing representation roundoff), fitted
    residual below 2% of local span, and any excluded boundary slope at least
    five times the local slope. A trend smaller than 32 ULPs is just noise.
    """
    samples=sorted(samples,key=lambda row:row['shot'])
    if len(samples)<3 or len({s['shot'] for s in samples})!=len(samples):
        return None,'fewer than three independent samples'
    before=[i for i,s in enumerate(samples) if s['shot']<target]
    after=[i for i,s in enumerate(samples) if s['shot']>target]
    if not before or not after or any(s['shot']==target for s in samples):
        return None,'target is not strictly bracketed by independent samples'
    lo,hi=before[-1],after[0]
    slopes=[(b['value']-a['value'])/(b['shot']-a['shot']) for a,b in zip(samples,samples[1:])]
    anchor=slopes[lo]
    if not anchor or not math.isfinite(anchor):
        return None,'no changing local trend between the bracketing values'
    bracket_unit=max(precision(samples[i]['value'],dtype) for i in (lo,hi))
    anchor_roundoff=8*bracket_unit/(samples[hi]['shot']-samples[lo]['shot'])

    def agrees(edge):
        slope=slopes[edge];a,b=samples[edge:edge+2]
        roundoff=8*max(precision(a['value'],dtype),precision(b['value'],dtype))/(b['shot']-a['shot'])
        return slope*anchor>0 and abs(slope-anchor)<=max(abs(anchor)*.05,roundoff+anchor_roundoff)

    left,right=lo,hi
    while left>0 and agrees(left-1):left-=1
    while right<len(samples)-1 and agrees(right):right+=1
    local=samples[left:right+1]
    if len(local)<3:
        return None,'the bracketing slope has no corroborating adjacent increment'
    boundaries=[]
    for edge in ([left-1] if left else [])+([right] if right<len(samples)-1 else []):
        ratio=abs(slopes[edge]/anchor)
        if ratio<5:
            return None,'nearby deviations are gradual/irregular rather than a clear regime break'
        boundaries.append(dict(before=samples[edge]['shot'],after=samples[edge+1]['shot'],
                               slope=slopes[edge],slope_ratio=ratio))
    values=[s['value'] for s in local]
    unit=max(precision(value,dtype) for value in values)
    span=max(values)-min(values)
    if span<32*unit:
        return None,'change is too small relative to floating-point precision'
    x=[s['shot']-target for s in local];mx=sum(x)/len(x);my=sum(values)/len(values)
    slope=sum((a-mx)*(b-my) for a,b in zip(x,values))/sum((a-mx)**2 for a in x)
    intercept=my-slope*mx
    residual=max(abs(y-(intercept+slope*t)) for t,y in zip(x,values))
    if residual>max(span*.02,8*unit):
        return None,'local fitted residual exceeds tolerance'
    a,b=samples[lo],samples[hi]
    weight=(target-a['shot'])/(b['shot']-a['shot'])
    estimate=a['value']+weight*(b['value']-a['value'])
    if not min(a['value'],b['value'])<=estimate<=max(a['value'],b['value']):
        return None,'estimate is outside the bracketing values'
    evidence=dict(policy=POLICY,target=target,estimate=estimate,
        before=a,after=b,weight=weight,local_samples=local,
        excluded_samples=samples[:left]+samples[right+1:],regime_breaks=boundaries,
        fitted_slope_per_shot=slope,fitted_value=intercept,max_fit_residual=residual,
        relative_fit_residual=residual/span,
        tolerances=dict(slope_relative=.05,residual_relative=.02,break_slope_ratio=5,min_span_ulps=32),
        caveat='Interpolation in shot-number space is inferred, not a recovered measurement; original inline bits are unknown.')
    return evidence,None


def propose_progression(path,usage,target,donors):
    samples=[];dtype=None;reason=None
    for donor in donors:
        node=donor['by_path'].get(path)
        if not node or node['usage']!=usage:
            samples.append(dict(shot=donor['shot'],unavailable='path or usage changes'))
            reason='path or usage changes in trend context'
            continue
        raw=donor['nci'][node['node']*42:(node['node']+1)*42]
        value=inline_value(raw,donor['nodes'])
        if value is None:
            samples.append(dict(shot=donor['shot'],unavailable='non-inline or missing value'))
            reason='trend context contains a non-inline or missing value'
            continue
        typ,_,payload=value
        decoded=decode_float(typ,payload)
        if decoded is None:
            samples.append(dict(shot=donor['shot'],dtype=typ,unavailable='not a finite floating-point inline scalar'))
            reason='not a finite floating-point inline scalar'
            continue
        if dtype is not None and typ!=dtype:
            reason='numeric datatype changes in trend context'
        dtype=typ
        samples.append(dict(shot=donor['shot'],dtype=typ,value=decoded,meaningful_value_hex=payload.hex()))
    review=dict(path=path,policy=POLICY,observations=sorted(samples,key=lambda s:s['shot']))
    if reason:
        return None,dict(review,accepted=False,reason=reason)
    evidence,reason=fit_progression(samples,target,dtype)
    if evidence is None:return None,dict(review,accepted=False,reason=reason)
    try:
        encoded=encode_float(dtype,evidence['estimate'])
    except (ValueError,OverflowError):
        return None,dict(review,accepted=False,reason='estimate is not representable in the source datatype')
    evidence['encoded_value']=decode_float(dtype,encoded)
    evidence['dtype']=dtype
    return dict(dtype=dtype,value=encoded,evidence=evidence),dict(review,accepted=True,evidence=evidence)

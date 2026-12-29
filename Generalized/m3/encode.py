"""Little-endian Havok spline payloads. Linear interpolation, one key per frame."""
import math
import struct
from .skeleton import unit


def _align(buf, alignment=4):
    buf.extend(bytes(-len(buf) % alignment))


def _knots(buf, count):
    # Clamped uniform degree one, count+2 knots. Knot values are bytes.
    buf.extend(struct.pack("<HBB", count-1, 1, 0))
    buf.extend(range(count))
    buf.append(count-1)


def _vector(buf, values, default):
    bounds = [(min(col),max(col)) for col in zip(*values)]
    moving = [i for i,(a,b) in enumerate(bounds) if b-a > 1e-7]
    if moving:
        _knots(buf, len(values))
        _align(buf)
    mask = 0
    for i,(a,b) in enumerate(bounds):
        if i in moving:
            mask |= 16 << i
            buf.extend(struct.pack("<ff", a,b))
        elif abs(a-default)>1e-7:
            mask |= 1 << i
            buf.extend(struct.pack("<f",a))
    for v in values:
        for i in moving:
            a,b = bounds[i]
            buf.extend(struct.pack("<H",round(65535*(v[i]-a)/(b-a))))
    _align(buf)
    return mask


def _quat40(q):
    # Three stored components are bounded by 1/sqrt(2). The index
    # and sign of the omitted (largest) component occupy bits 36..38.
    biggest = max(range(4), key=lambda i:abs(q[i]))
    bits = (biggest + 4*int(q[biggest]<0)) << 36
    shift = 0
    for i,value in enumerate(q):
        if i!=biggest:
            bits |= (2047 + round(value * (math.sqrt(2)*2047))) << shift
            shift += 12
    return bits.to_bytes(5, "little")


def _rotation(buf, values):
    if all(q == values[0] for q in values):
        if values[0] == (0,0,0,1):
            return 0
        mask = 15
        values = values[:1]
    else:
        _knots(buf, len(values))
        mask = 240
    for q in values:
        buf.extend(_quat40(unit(q)))
    _align(buf)
    return mask


def encode(tracks, frames, size=256):
    if frames < 1 or not 2 <= size <= 256 or not tracks:
        raise ValueError("Invalid spline dimensions")
    for t in tracks:
        for seq,n in ((t.translations,3),(t.rotations,4),(t.scales,3)):
            if len(seq)!=frames or any(len(x)!=n or not all(map(math.isfinite,x)) for x in seq):
                raise ValueError("Invalid channel samples")
    data = bytearray()
    offsets, ends = [], []
    for start in range(0,max(1,frames-1),size-1):
        offsets.append(len(data))
        section = slice(start,start+size)
        block = bytearray(len(tracks)*4)
        for i,t in enumerate(tracks):
            block[4*i:4*i+4] = bytes((
                0x45, _vector(block,t.translations[section],0),
                _rotation(block,t.rotations[section]), _vector(block,t.scales[section],1)))
        ends.append(len(block))
        _align(block,16)
        data.extend(block)
    return bytes(data), offsets, ends

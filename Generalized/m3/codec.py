"""Small reader for little-endian hkaSplineCompressedAnimation, quantization 0x45 or 0x49."""
from bisect import bisect_right
import math
import struct
import xml.etree.ElementTree as ET

from .retarget import Samples
from .skeleton import unit


def parse_fo4_packfile_animation(path):
    obj, = ET.parse(path).findall(".//hkobject[@class='hkaSplineCompressedAnimation']")
    def field(name):
        return obj.findtext(f"hkparam[@name='{name}']","").strip()
    if field("endian") not in ("","0"):
        raise ValueError("Unsupported byte order")
    return dict(num_tracks=int(field("numberOfTransformTracks")),num_frames=int(field("numFrames")),
                num_blocks=int(field("numBlocks")),max_frames_per_block=int(field("maxFramesPerBlock")),
                mask_and_quant_size=int(field("maskAndQuantizationSize")),duration=float(field("duration")),
                block_duration=float(field("blockDuration")),frame_duration=float(field("frameDuration")),
                block_offsets=list(map(int,field("blockOffsets").split())),
                data=bytes(map(int,field("data").split())))


def sample(controls, knots, degree, frame):
    """de Boor interpolation with clamped endpoints and repeated knots."""
    if frame<=knots[degree]:
        return controls[0]
    if frame>=knots[len(controls)]:
        return controls[-1]
    k = bisect_right(knots,frame)-1
    if degree==1 and knots[k]==frame:
        return controls[k-1]
    temp = controls[k-degree:k+1]
    for r in range(1,degree+1):
        for j in range(degree,r-1,-1):
            i = k-degree+j
            a = (frame-knots[i])/(knots[i+degree-r+1]-knots[i])
            temp[j]=[x+(y-x)*a for x,y in zip(temp[j-1],temp[j])]
    return temp[-1]


class Block:
    def __init__(self,data,mask,frames):
        self.data,self.offset,self.frames = data,mask,frames

    def take(self,n):
        if self.offset+n>len(self.data):
            raise ValueError("Short spline payload")
        self.offset+=n
        return self.data[self.offset-n:self.offset]

    def align(self):
        self.take(-self.offset % 4)

    def curve(self):
        last,d = struct.unpack("<HB",self.take(3))
        knots = self.take(last+d+2)
        if not 1<=d<=3 or last<d or any(a>b for a,b in zip(knots,knots[1:])):
            raise ValueError(f"Malformed spline at {self.offset}, degree {d}")
        return last+1,d,knots

    def vector(self,mask,default):
        if mask & 0x88 or mask & (mask>>4):
            raise ValueError("Invalid vector mask")
        if mask>>4:
            n,d,knots = self.curve()
            self.align()
        base = [default]*3
        spans = []
        for i in range(3):
            if mask & (1<<i):
                base[i], = struct.unpack("<f",self.take(4))
            elif mask & (16<<i):
                lo,hi = struct.unpack("<ff",self.take(8))
                spans.append((i,lo,(hi-lo)/65535))
        if not spans:
            return [base.copy() for _ in range(self.frames)]
        controls=[]
        for _ in range(n):
            point=base.copy()
            for i,lo,step in spans:
                point[i]=lo+step*int.from_bytes(self.take(2),"little")
            controls.append(point)
        self.align()
        return [list(sample(controls,knots,d,f)) for f in range(self.frames)]

    def q40(self):
        bits=int.from_bytes(self.take(5),"little")
        q=[(((bits>>i)&4095)-2047)/(2047*math.sqrt(2)) for i in (0,12,24)]
        rem=1-sum(v*v for v in q)
        if rem<0:
            raise ValueError("Invalid quaternion")
        q.insert((bits>>36)&3, math.sqrt(rem)*(-1 if bits&(1<<38) else 1))
        return q

    def q48(self):
        a,b,c = struct.unpack("<3H",self.take(6))
        omitted = (a>>15) | ((b>>15)<<1)
        q = [((v&32767)-16383)/(16383*math.sqrt(2)) for v in (a,b,c)]
        q.insert(omitted, math.sqrt(1-sum(v*v for v in q))*(-1 if c>>15 else 1))
        return q

    def rotation(self,mask,quant):
        read = self.q40 if quant==0x45 else self.q48
        if mask>>4:
            n,d,knots=self.curve()
            if quant==0x49:
                self.take(self.offset%2)
            controls=[read() for _ in range(n)]
            values=[list(unit(sample(controls,knots,d,f))) for f in range(self.frames)]
        else:
            q=read() if mask else [0.,0.,0.,1.]
            values=[q.copy() for _ in range(self.frames)]
        self.align()
        return values


def decompress_spline_animation(data,num_tracks,num_frames,num_blocks,max_frames_per_block,
                                mask_and_quant_size,block_offsets,frame_duration):
    stride=max_frames_per_block-1
    if not (0<stride<=255 and 0<num_tracks and 0<num_frames and
            num_blocks==len(block_offsets)==max(1,math.ceil((num_frames-1)/stride)) and
            mask_and_quant_size==4*num_tracks and block_offsets[0]==0 and
            all(a<b for a,b in zip(block_offsets,[*block_offsets[1:],len(data)]))):
        raise ValueError("Inconsistent transform-only spline dimensions")
    results=[Samples([],[],[]) for _ in range(num_tracks)]
    for i,start in enumerate(block_offsets):
        end=block_offsets[i+1] if i+1<num_blocks else len(data)
        frames=stride if i+1<num_blocks else num_frames-i*stride
        b=Block(data[start:end],mask_and_quant_size,frames)
        for j,t in enumerate(results):
            quant,pos,rot,scl=b.data[4*j:4*j+4]
            if quant not in (0x45,0x49):
                raise ValueError(f"Unsupported quantization {quant:#x} at {i}/{j}")
            t.translations.extend(b.vector(pos,0.))
            t.rotations.extend(b.rotation(rot,quant))
            t.scales.extend(b.vector(scl,1.))
        if not 0<=len(b.data)-b.offset<16:
            raise ValueError(f"Unexpected trailing data in block {i}: {len(b.data)-b.offset}")
    return results


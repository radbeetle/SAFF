"""Reference transforms are parent-local. Quaternion storage is xyzw."""
from dataclasses import dataclass
from pathlib import Path
import math
import re
import xml.etree.ElementTree as ET


@dataclass
class Skeleton:
    bones: list
    parents: list
    t: list
    q: list
    s: list


def unit(q):
    length = math.hypot(*q)
    if not (1e-8 < length < math.inf):
        raise ValueError("Degenerate rotation")
    return tuple(v / length for v in q)


def mul(a,b):
    x,y,z,w = a
    i,j,k,r = b
    return (w*i+x*r+y*k-z*j, w*j+y*r+z*i-x*k,
            w*k+z*r+x*j-y*i, w*r-x*i-y*j-z*k)


def inv(q):
    x,y,z,w = q
    return -x,-y,-z,w


def parse_packfile_skeleton(path):
    obj = ET.parse(path).find(".//hkobject[@class='hkaSkeleton']")
    def field(name):
        return obj.find(f"hkparam[@name='{name}']")
    bones = [b.findtext("hkparam[@name='name']") for b in field("bones")]
    parents = [int(p) if p != "65535" else -1 for p in field("parentIndices").text.split()]
    values = [tuple(map(float, v.split())) for v in re.findall(r'\(([^()]*)\)',field("referencePose").text)]
    if (len(set(bones)) != len(bones) or len(parents) != len(bones)
            or any(not -1 <= p < i for i,p in enumerate(parents)) or len(values)!=3*len(bones)):
        raise ValueError("Inconsistent skeleton hierarchy")
    return Skeleton(bones,parents,[x[:3] for x in values[::3]],
                    list(map(unit,values[1::3])),[x[:3] for x in values[2::3]])

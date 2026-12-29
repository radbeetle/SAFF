"""Rest-frame change of basis and motion policies, independent of HKX packing."""
from dataclasses import dataclass
import json
import math
from .skeleton import Skeleton, inv, mul, parse_packfile_skeleton, unit


@dataclass
class Samples:
    translations: list
    rotations: list
    scales: list


def track_count(directory,target):
    spec = json.loads((directory/"human.json").read_text())
    skeleton = parse_packfile_skeleton(directory/spec["target"])
    return skeleton.bones.index(spec["profiles"][target]["through"])+1


def anatomy_tracks(names,tracks):
    """Diagnostic hook for extended source tracks.

    The public Standard95 distribution excludes ZeX/SOS data and extended
    anatomy mapping; this hook returns no mapped extended tracks.
    """
    return {}


def axes(skel):
    world = []
    for local,parent in zip(skel.q,skel.parents):
        world.append(unit(mul(world[parent],local)) if parent >= 0 else unit(local))
    return world


def continuous(values):
    result = []
    for v in values:
        q = unit(v)
        if result and sum(x*y for x,y in zip(q,result[-1])) < 0:
            q = tuple(-x for x in q)
        result.append(q)
    return result


def split_roll(values):
    """Factor q = swing * rollX, keep swing proximal, conserve total rotation."""
    proximal,distal = [],[]
    previous = 0
    for q in values:
        x,_,_,w = q
        # At a perpendicular half-turn twist is undefined. Continue the last roll.
        angle = previous
        if math.hypot(x,w)>1e-8:
            angle += math.remainder(2*math.atan2(x,w)-previous,math.tau)
        third = (math.sin(angle/6),0,0,math.cos(angle/6))
        proximal.append(mul(q,inv(mul(third,third))))
        distal.append(third)
        previous = angle
    return continuous(proximal),continuous(distal)


def displacement(value, origin, base, parent_basis):
    d = tuple(a-b for a,b in zip(value,origin))
    delta = mul(mul(parent_basis,(*d,0)),inv(parent_basis))
    return tuple(x+y for x,y in zip(base,delta))


def calibrate(target, idle_names, idle, keep):
    # Explicit exclusions preserve the qualified reference spine/head and helper.
    by_name = dict(zip(idle_names,idle))
    changed = []
    for i,name in enumerate(target.bones):
        if name in keep:
            continue
        pose = by_name[name]
        target.q[i] = unit(pose.rotations[0])
        target.t[i] = tuple(pose.translations[0])
        changed.append(name)
    return changed


def transfer(src,dst,mapping,channels,count,spec):
    """Mapping associates semantic target names with source names."""
    sw,tw = axes(src),axes(dst)
    frames = len(next(iter(channels.values())).rotations)
    output = []
    for j,name in enumerate(dst.bones[:count]):
        t,q = dst.t[j],dst.q[j]
        source = mapping.get(name)
        track = Samples([t]*frames,[q]*frames,[(1.,1.,1.)]*frames)
        if source in channels:
            k = src.bones.index(source)
            # C changes source bone coordinates to target bone coordinates.
            # P changes the corresponding parent coordinates. Child-local
            # animation maps as P A C^-1, including unequal parent chains.
            c = unit(mul(inv(tw[j]),sw[k]))
            p = unit(mul(mul(q,c),inv(src.q[k])))
            channel = channels[source]
            track.rotations = continuous(mul(mul(p,a),inv(c)) for a in channel.rotations)
            if name in spec["translation"]:
                track.translations = [displacement(v,src.t[k],t,p) for v in channel.translations]
        output.append(track)
    for chain in spec["roll_chains"]:
        if mapping.get(chain[0]) not in channels:
            continue
        a,b,c = [dst.bones.index(n) for n in chain]
        if dst.parents[b]!=a or dst.parents[c]!=b:
            raise ValueError("Roll chain is not serial")
        # The distal reference rolls are small but nonzero. Preserve the
        # full calibrated wrist frame when replacing both distal locals.
        tail = mul(dst.q[b],dst.q[c])
        aggregate = [unit(mul(q,tail)) for q in output[a].rotations]
        output[a].rotations, shared = split_roll(aggregate)
        output[b].rotations = output[c].rotations = shared
    return output

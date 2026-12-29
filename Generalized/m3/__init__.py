"""Public M3 codec and profile boundary for the generalized runner."""
from pathlib import Path
import xml.etree.ElementTree as ET

from .skeleton import parse_packfile_skeleton
from .retarget import anatomy_tracks, track_count
from .encode import encode
from .. import annotations as annotation_utils


from .codec import parse_fo4_packfile_animation, decompress_spline_animation


TEMPLATE = Path(__file__).parent / "tools" / "fo4_animation_template.xml"


def generate_fo4_xml(tracks, num_frames, duration, frame_duration, *,
                     annotations=(), num_anim_tracks=None):
    """Populate the schema of the pinned FO4 animation template.

    Preserved timed annotation events are emitted on target track 0; all
    target ``trackName`` values remain empty (implicit FO4 binding).
    """
    if num_anim_tracks not in (None,len(tracks)):
        raise ValueError("Unsupported events or inconsistent track count")
    data, offsets, ends = encode(tracks,num_frames)
    root = ET.parse(TEMPLATE).getroot()
    section = root.find("hksection")
    # The template may already carry a reference frame; the generated file gets
    # exactly one, created below with a free object name.
    for stale in section.findall("hkobject[@class='hkaDefaultAnimatedReferenceFrame']"):
        section.remove(stale)
    animation = section.find("hkobject[@class='hkaSplineCompressedAnimation']")
    binding = section.find("hkobject[@class='hkaAnimationBinding']")

    def field(obj,key):
        return obj.find(f"hkparam[@name='{key}']")

    def array(obj,key,values):
        a = field(obj,key)
        a.set("numelements",str(len(values)))
        a.text = " ".join(map(str,values))

    count = len(tracks)
    ann = field(animation,"annotationTracks")
    ann.clear()
    ann.set("name","annotationTracks")
    ann.set("numelements",str(count))
    nodes = []
    for i,_ in enumerate(tracks):
        node = ET.SubElement(ann,"hkobject")
        ET.SubElement(node,"hkparam",name="trackName")
        ET.SubElement(node,"hkparam",name="annotations",numelements="0")
        nodes.append(node)
    annotation_utils.write_events(nodes[0], annotations)
    # Use true endpoint spacing, avoiding accumulation of six-decimal XML error.
    interval = duration/(num_frames-1) if num_frames>1 else frame_duration
    if abs(interval-frame_duration)>1e-6:
        raise ValueError("Inconsistent frame timing")
    for key,value in dict(duration=duration,numberOfTransformTracks=count,
                          extractedMotion="#94",numFrames=num_frames,numBlocks=len(offsets),
                          maxFramesPerBlock=256,maskAndQuantizationSize=4*count,
                          blockDuration=255*interval,blockInverseDuration=1/(255*interval),
                          frameDuration=interval).items():
        field(animation,key).text = str(value)
    array(animation,"blockOffsets",offsets)
    array(animation,"floatBlockOffsets",ends)
    array(animation,"data",data)
    array(binding,"transformTrackToBoneIndices",[])
    used = {obj.get("name") for obj in section.findall("hkobject") if obj.get("name")}
    index = 90
    while f"#{index}" in used:
        index += 1
    ref_name = f"#{index}"
    field(animation,"extractedMotion").text = ref_name
    ref = ET.SubElement(section,"hkobject",{"class":"hkaDefaultAnimatedReferenceFrame",
                                             "name":ref_name,"signature":"0x60f8e0b8"})
    for key,value in dict(up="(0 0 1 0)",forward="(1 0 0 0)",duration=duration).items():
        ET.SubElement(ref,"hkparam",name=key).text = str(value)
    ET.SubElement(ref,"hkparam",name="referenceFrameSamples",
                  numelements=str(num_frames)).text = " ".join(["(0 0 0 0)"]*num_frames)
    ET.indent(root)
    return ET.tostring(root,encoding="ascii",xml_declaration=True).decode("ascii")


"""Minimal native NAF emission and closed-package validation."""

from __future__ import annotations

import os
import re
import stat
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from .pose_naming import is_reparse, sanitize
from .profile import sha256_file


__all__ = ["NafPose", "emit_naf", "validate_package"]
_MESH_PARTS = ("Meshes", "Actors", "Character", "Animations")
_XML_PARTS = ("NAF", "XMLs")
_SHA256 = re.compile(r"[0-9a-fA-F]{64}\Z")


@dataclass(frozen=True)
class NafPose:
    """One converted pose's stable NAF identity."""

    animation_id: str
    position_id: str
    mesh_filename: str
    sha256: str
    tags: tuple[str, ...]


def _paths(data: Path, pack: str) -> tuple[Path, Path, Path]:
    mesh = data.joinpath(*_MESH_PARTS, pack)
    xml = data.joinpath(*_XML_PARTS, pack)
    return mesh, xml / f"{pack}_animationData.xml", xml / f"{pack}_positionData.xml"


def _safe(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return sanitize(value) == value
    except (TypeError, ValueError):
        return False


def _tags(values: tuple[str, ...]) -> tuple[str, ...]:
    if not isinstance(values, tuple):
        raise ValueError("tags must be a tuple")
    tags: list[str] = []
    seen: set[str] = set()
    for raw in values:
        tag = raw.strip() if isinstance(raw, str) else ""
        if not tag or "," in tag or any(ord(c) < 32 or ord(c) == 127 for c in tag):
            raise ValueError(f"invalid tag: {raw!r}")
        if tag.casefold() in seen:
            raise ValueError(f"duplicate tag: {tag!r}")
        seen.add(tag.casefold())
        tags.append("Pose" if tag.casefold() == "pose" else tag)
    if "pose" not in seen:
        tags.insert(0, "Pose")
    return tuple(tags)


def _plan(pack: str, poses: list[NafPose]) -> tuple[list[tuple[str, ...]], list[str]]:
    errors: list[str] = []
    tags: list[tuple[str, ...]] = []
    if not _safe(pack):
        errors.append("pack is not one sanitized filename component")
    if not isinstance(poses, list) or not poses:
        return [], errors + ["poses must be a non-empty list"]

    seen = {"animation": {}, "position": {}, "mesh": {}}
    for index, pose in enumerate(poses):
        if not isinstance(pose, NafPose):
            errors.append(f"poses[{index}] is not a NafPose")
            continue
        filename = pose.mesh_filename
        valid = (
            _safe(pose.animation_id),
            _safe(pose.position_id),
            isinstance(filename, str) and filename.endswith(".hkx") and _safe(filename[:-4]),
            isinstance(pose.sha256, str) and bool(_SHA256.fullmatch(pose.sha256)),
        )
        if not all(valid):
            errors.append(f"poses[{index}] has an unsafe ID, mesh name, or hash")
        try:
            tags.append(_tags(pose.tags))
        except ValueError as exc:
            tags.append(())
            errors.append(f"poses[{index}].tags: {exc}")
        for kind, value in (
            ("animation", pose.animation_id),
            ("position", pose.position_id),
            ("mesh", filename),
        ):
            if isinstance(value, str):
                previous = seen[kind].get(value.casefold())
                if previous is None:
                    seen[kind][value.casefold()] = value
                else:
                    errors.append(f"{kind} collision/shared path: {previous!r}, {value!r}")
    for key in seen["animation"].keys() & seen["position"].keys():
        errors.append("animation/position namespace collision")
    return tags, errors


def _documents(
    pack: str, poses: list[NafPose], tags: list[tuple[str, ...]]
) -> tuple[ET.Element, ET.Element]:
    animation, position = ET.Element("animationData"), ET.Element("positionData")
    ET.SubElement(animation, "defaults", {"skeleton": "Human", "loadPriority": "0"})
    ET.SubElement(position, "defaults", {"loadPriority": "0"})
    actor_root = "\\".join(("Actors", "Character", "Animations", pack))
    for pose, pose_tags in zip(poses, tags, strict=True):
        node = ET.SubElement(
            animation, "animation", {"id": pose.animation_id, "tags": ",".join(pose_tags)}
        )
        ET.SubElement(
            node, "actor", {"file": f"{actor_root}\\{pose.mesh_filename}"}
        )
        ET.SubElement(
            position,
            "position",
            {
                "id": pose.position_id,
                "animation": pose.animation_id,
                "tags": ",".join(pose_tags),
            },
        )
    return animation, position


def _render(root: ET.Element) -> str:
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True).decode() + "\n"


def _under(root: Path, path: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _parents(files: set[str]) -> set[str]:
    result: set[str] = set()
    for name in files:
        parent = Path(name).parent
        while parent != Path("."):
            result.add(parent.as_posix())
            parent = parent.parent
    return result


def _inventory(
    data: Path, expected_files: set[str], *, require_xml: bool, forbid_xml: bool
) -> tuple[Path, list[str]]:
    errors: list[str] = []
    try:
        root = data.resolve(strict=True)
    except OSError as exc:
        return data, [f"cannot resolve Data root: {exc}"]
    if not root.is_dir() or is_reparse(data):
        return root, ["Data root is not a safe directory"]

    actual_files: set[str] = set()
    actual_dirs: set[str] = set()
    for current, directories, files in os.walk(root, followlinks=False):
        path = Path(current)
        kept = []
        for name in sorted(directories):
            child = path / name
            if is_reparse(child):
                errors.append(f"link/junction: {child.relative_to(root)}")
            else:
                kept.append(name)
                actual_dirs.add(child.relative_to(root).as_posix())
        directories[:] = kept
        for name in sorted(files):
            child = path / name
            info = child.lstat()
            if is_reparse(child) or info.st_nlink > 1:
                errors.append(f"linked file: {child.relative_to(root)}")
            elif not stat.S_ISREG(info.st_mode):
                errors.append(f"non-regular file: {child.relative_to(root)}")
            actual_files.add(child.relative_to(root).as_posix())

    def compare(actual: set[str], expected: set[str], kind: str) -> None:
        folded = {name.casefold(): name for name in expected}
        for name in actual - expected:
            canonical = folded.get(name.casefold())
            errors.append(
                f"unexpected {kind}: {name}"
                if canonical is None
                else f"{kind} case mismatch: {name!r}, expected {canonical!r}"
            )

    compare(actual_files, expected_files, "file")
    compare(actual_dirs, _parents(expected_files), "directory")
    required = expected_files if require_xml else {
        name for name in expected_files if not name.startswith("NAF/")
    }
    errors.extend(f"missing file: {name}" for name in sorted(required - actual_files))
    if forbid_xml:
        errors.extend(
            f"refusing overwrite: {name}"
            for name in sorted(actual_files)
            if name.startswith("NAF/")
        )
    for name in expected_files:
        target = root / Path(name.replace("/", os.sep))
        if not _under(root, target.resolve(strict=False)):
            errors.append(f"path escapes Data: {name}")
    return root, errors


def _layout(pack: str, poses: list[NafPose]) -> set[str]:
    mesh, animation, position = _paths(Path(), pack)
    return {
        p.as_posix()
        for p in (animation, position, *(mesh / pose.mesh_filename for pose in poses))
    }


def _hash_errors(mesh: Path, poses: list[NafPose]) -> list[str]:
    return [
        f"hash mismatch: {pose.mesh_filename}"
        for pose in poses
        if (mesh / pose.mesh_filename).is_file()
        and sha256_file(mesh / pose.mesh_filename) != pose.sha256.lower()
    ]


def _read_xml(path: Path, tag: str, errors: list[str]) -> ET.Element | None:
    try:
        text = path.read_text(encoding="utf-8")
        if "<!DOCTYPE" in text or "<!ENTITY" in text:
            raise ValueError("DTD/entity declarations are forbidden")
        parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
        root = ET.fromstring(text, parser=parser)
    except (OSError, UnicodeError, ValueError, ET.ParseError) as exc:
        errors.append(f"invalid XML {path.name}: {exc}")
        return None
    if root.tag != tag:
        errors.append(f"{path.name} has root {root.tag!r}")
        return None
    return root


def _same(
    actual: ET.Element, expected: ET.Element, label: str, errors: list[str]
) -> None:
    if not isinstance(actual.tag, str) or actual.tag != expected.tag:
        errors.append(f"{label}: tag {actual.tag!r}, expected {expected.tag!r}")
        return
    if actual.attrib != expected.attrib:
        errors.append(f"{label}: attributes differ")
    if len(actual) != len(expected):
        errors.append(f"{label}: child count differs")
    if any((node.text or "").strip() or (node.tail or "").strip() for node in (actual, *actual)):
        errors.append(f"{label}: non-whitespace text")
    for index, (left, right) in enumerate(zip(actual, expected)):
        _same(left, right, f"{label}/{index}", errors)


def _prepare(
    data: Path, pack: str, poses: list[NafPose], *, complete: bool
) -> tuple[Path, Path, Path, Path, list[tuple[str, ...]]]:
    tags, errors = _plan(pack, poses)
    data = Path(data)
    if not errors and not data.is_dir():
        errors.append(f"Data root is not a directory: {data}")
    if errors:
        raise ValueError("Invalid NAF pose plan or payload:\n- " + "\n- ".join(errors))
    root, errors = _inventory(
        data, _layout(pack, poses), require_xml=complete, forbid_xml=not complete
    )
    if errors:
        raise ValueError("Invalid NAF package:\n- " + "\n- ".join(errors))
    mesh, animation, position = _paths(root, pack)
    errors.extend(_hash_errors(mesh, poses))
    if errors:
        raise ValueError("Invalid NAF package:\n- " + "\n- ".join(errors))
    return root, mesh, animation, position, tags


def emit_naf(data: Path, pack: str, poses: list[NafPose]) -> None:
    """Write the two NAF XML documents; converted HKXs must already exist."""

    root, _, animation_xml, position_xml, tags = _prepare(data, pack, poses, complete=False)
    animation, position = _documents(pack, poses, tags)
    current = root
    for part in animation_xml.parent.relative_to(root).parts:
        current /= part
        if current.exists() and (is_reparse(current) or not current.is_dir()):
            raise ValueError(f"unsafe package directory: {current}")
        current.mkdir(exist_ok=True)
    for path, tree in ((animation_xml, animation), (position_xml, position)):
        with path.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(_render(tree))


def validate_package(data: Path, pack: str, poses: list[NafPose]) -> list[str]:
    """Validate all package inputs, files, links, hashes, and XML structure."""

    _, _, animation_xml, position_xml, tags = _prepare(data, pack, poses, complete=True)
    errors: list[str] = []
    expected_animation, expected_position = _documents(pack, poses, tags)
    for path, tag, expected, label in (
        (animation_xml, "animationData", expected_animation, "animationData"),
        (position_xml, "positionData", expected_position, "positionData"),
    ):
        actual = _read_xml(path, tag, errors)
        if actual is not None:
            _same(actual, expected, label, errors)
    if errors:
        raise ValueError("Invalid NAF package:\n- " + "\n- ".join(errors))
    return [
        "pose plan: unique IDs, one-to-one meshes, safe names, canonical tags",
        "layout: closed Meshes/NAF file and directory set under Data",
        "containment: all publication paths resolve inside Data",
        "links: no symlinks, junctions, or hard-linked files",
        "hashes: every HKX matches its declared SHA-256",
        "XML: exact tag, attribute, child-order, and whitespace structure",
        "NAF: Human defaults, one Any-gender actor, direct HKX references",
        "standalone: no offsets, groups, stages, ESP, AAF, or extra files",
    ]

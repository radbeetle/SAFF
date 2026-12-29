"""Deterministic, Windows-safe identities for standalone static poses.

The source path supplied to :func:`plan_name` is a candidate path relative to
the configured pose-directory root.  Source identity remains POSIX-style and
case-sensitive even when the files are read from Windows.  Generated names use
ASCII letters, digits and underscores only.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import stat
from typing import Iterable


MAX_COMPONENT_LENGTH = 255

_UNSAFE_RUN = re.compile(r"[^A-Za-z0-9_]+")
_WINDOWS_INVALID_PATH_CHARACTERS = frozenset('<>:"|?*')
_WINDOWS_RESERVED_BASENAMES = frozenset(
    {
        "CLOCK$",
        "CON",
        "CONIN$",
        "CONOUT$",
        "NUL",
        "PRN",
        *(f"COM{number}" for number in range(1, 10)),
        *(f"LPT{number}" for number in range(1, 10)),
    }
)


@dataclass(frozen=True, slots=True)
class PoseName:
    """The three collision-sensitive names generated for one source pose."""

    animation_id: str
    position_id: str
    mesh_file: str


def _component_problem(name: str) -> str | None:
    """Return why *name* is not a safe Windows filename component."""

    if not name:
        return "empty result"
    if len(name) > MAX_COMPONENT_LENGTH:
        return f"length {len(name)} exceeds {MAX_COMPONENT_LENGTH}"
    if name.endswith((".", " ")):
        return "trailing dot or space is not a valid Windows filename ending"
    if name.split(".", 1)[0].upper() in _WINDOWS_RESERVED_BASENAMES:
        return "Windows reserved device name"
    if any(character in _WINDOWS_INVALID_PATH_CHARACTERS for character in name):
        return "contains a Windows-invalid filename character"
    return None


def _checked_component(name: str, *, label: str) -> str:
    problem = _component_problem(name)
    if problem is not None:
        raise ValueError(f"{label} is unsafe: {problem}")
    return name


def sanitize(value: str) -> str:
    """Return one deterministic ASCII Windows filename component.

    Unsupported runs become one underscore and leading/trailing underscores are
    removed.  Empty, overlong or Windows-reserved results are rejected rather
    than truncated or silently rewritten, because truncation can manufacture a
    collision.
    """

    if not isinstance(value, str):
        raise TypeError("value must be a string")

    result = _UNSAFE_RUN.sub("_", value).strip("_")
    if not result:
        raise ValueError(f"value {value!r} has no usable ASCII letters, digits or underscores")

    return _checked_component(result, label=f"sanitized value {value!r}")


def _canonical_relative(relative: str) -> PurePosixPath:
    """Validate and return a canonical POSIX source-relative path."""

    if not isinstance(relative, str):
        raise TypeError("relative must be a string")
    if not relative:
        raise ValueError("relative source path must not be empty")
    if "\\" in relative:
        raise ValueError("relative source path must use POSIX '/' separators")
    if "\x00" in relative or any(ord(character) < 32 for character in relative):
        raise ValueError("relative source path contains a control character")

    path = PurePosixPath(relative)
    if path.is_absolute():
        raise ValueError("relative source path must not be absolute")
    if not path.parts or path.as_posix() != relative:
        raise ValueError("relative source path must be canonical POSIX form")

    for part in path.parts:
        if part in {".", ".."}:
            raise ValueError("relative source path must not contain '.' or '..' components")
        if any(character in _WINDOWS_INVALID_PATH_CHARACTERS for character in part):
            raise ValueError(f"relative source path component {part!r} is invalid on Windows")
        _checked_component(part, label=f"source path component {part!r}")

    if path.suffix.casefold() != ".hkx":
        raise ValueError("source pose must have an .hkx filename")
    return path


def _pose_stem(relative: PurePosixPath, alias: str | None) -> str:
    if alias is None:
        return sanitize(relative.stem)
    if not isinstance(alias, str):
        raise TypeError("alias must be a string or None")
    if "/" in alias or "\\" in alias:
        raise ValueError("alias must be one filename stem, not a path")

    alias = alias.strip()
    if alias.casefold().endswith(".hkx"):
        alias = alias[:-4]
    return sanitize(alias)


def _join_stem(parts: Iterable[str]) -> str:
    stem = "_".join(parts)
    return _checked_component(stem, label="generated pose stem")


def plan_name(
    prefix: str,
    relative: str,
    *,
    alias: str | None = None,
    folder_qualified: bool = False,
) -> PoseName:
    """Plan readable NAF IDs and a Windows-safe converted HKX filename.

    ``relative`` is interpreted below the configured source root and must be a
    canonical POSIX relative path.  An explicit ``alias`` replaces only the
    source filename stem.  When ``folder_qualified`` is true, all source parent
    folders qualify the stem in source-path order, for example
    ``Sitting/Chair/Cute_Pose.hkx`` becomes ``PREFIX_Sitting_Chair_Cute_Pose``.

    The returned ``mesh_file`` is one filename component.  Callers remain
    responsible for applying their fixed package-relative Meshes directory and
    checking the final resolved path against the package root.
    """

    source_path = _canonical_relative(relative)
    prefix_component = sanitize(prefix)
    pose_component = _pose_stem(source_path, alias)
    stem_parts = [prefix_component]
    if folder_qualified:
        stem_parts.extend(sanitize(part) for part in source_path.parts[:-1])
    stem_parts.append(pose_component)
    position_id = _join_stem(stem_parts)
    animation_id = _checked_component(position_id + "_Anim", label="animation ID")
    mesh_file = _checked_component(position_id + ".hkx", label="mesh filename")
    return PoseName(
        animation_id=animation_id,
        position_id=position_id,
        mesh_file=mesh_file,
    )


def _validate_planned_name(source: str, plan: PoseName) -> None:
    if not isinstance(source, str):
        raise TypeError("collision-plan source keys must be strings")
    _canonical_relative(source)
    if not isinstance(plan, PoseName):
        raise TypeError(f"collision plan for {source!r} must be a PoseName")

    _checked_component(plan.animation_id, label=f"animation ID for {source!r}")
    _checked_component(plan.position_id, label=f"position ID for {source!r}")
    if "/" in plan.mesh_file or "\\" in plan.mesh_file:
        raise ValueError(f"mesh filename for {source!r} must be one filename component")
    if PureWindowsPath(plan.mesh_file).name != plan.mesh_file:
        raise ValueError(f"mesh filename for {source!r} must be one filename component")
    _checked_component(plan.mesh_file, label=f"mesh filename for {source!r}")
    if PurePosixPath(plan.mesh_file).suffix.casefold() != ".hkx":
        raise ValueError(f"mesh filename for {source!r} must end in .hkx")


def name_collisions(plans: dict[str, PoseName]) -> dict[str, list[str]]:
    """Return every source involved in an ID or case-insensitive mesh collision.

    Animation and position IDs share one collision namespace.  Comparisons are
    case-insensitive because Windows path and tooling comparisons commonly are.
    Mesh filenames use a normalized casefold comparison.  Values list the other
    conflicting source-relative paths, never invented aliases or counters.
    """

    id_groups: dict[str, set[str]] = defaultdict(set)
    mesh_groups: dict[str, set[str]] = defaultdict(set)
    for source, plan in plans.items():
        _validate_planned_name(source, plan)
        id_groups[plan.animation_id.casefold()].add(source)
        id_groups[plan.position_id.casefold()].add(source)
        mesh_key = PureWindowsPath(plan.mesh_file).as_posix().casefold()
        mesh_groups[mesh_key].add(source)

    conflicting: dict[str, set[str]] = defaultdict(set)
    for groups in (id_groups, mesh_groups):
        for sources in groups.values():
            if len(sources) < 2:
                continue
            for source in sources:
                conflicting[source].update(sources - {source})

    return {
        source: sorted(peers, key=lambda value: (value.casefold(), value))
        for source, peers in sorted(
            conflicting.items(), key=lambda item: (item[0].casefold(), item[0])
        )
    }


def is_reparse(path: Path) -> bool:
    """Return whether the final path component is a link or reparse point.

    ``lstat`` prevents a symbolic link from being followed.  On Windows the
    reparse attribute also covers junctions and other reparse points.  A path
    that does not exist is not a reparse point.  Callers that traverse parent
    directories should inspect each existing ancestor as well because a file
    itself can be ordinary while an ancestor is a junction.
    """

    try:
        metadata = Path(path).lstat()
    except FileNotFoundError:
        return False

    if stat.S_ISLNK(metadata.st_mode):
        return True
    reparse_attribute = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    file_attributes = getattr(metadata, "st_file_attributes", 0)
    if reparse_attribute and (file_attributes & reparse_attribute):
        return True
    return bool(getattr(metadata, "st_reparse_tag", 0))


__all__ = [
    "MAX_COMPONENT_LENGTH",
    "PoseName",
    "is_reparse",
    "name_collisions",
    "plan_name",
    "sanitize",
]

"""Explicit, pinned conversion profile for the known-good Skyrim-human ->
Fallout-4-human environment.

A profile is a qualified conversion environment.  It is not permission to
substitute arbitrary skeleton XMLs, idle poses, codecs, or tool versions.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional, Tuple


TOOLS = Path(__file__).resolve().parent / "m3" / "tools"
POSE_DATA = Path(__file__).resolve().parent / "m3" / "pose_data"
JAVA_ENV_VAR = "GENERALIZED_JAVA"

# Public vanilla Fallout 4 human output is the 95-track Standard95 layout.
# ZeX/SOS extended-skeleton assets and experimental paths are excluded from
# the public source repository.
INTERNAL_STANDARD_TARGET = "standard"
CANONICAL_HUMAN_TARGET = INTERNAL_STANDARD_TARGET
TARGET_CHOICES = (INTERNAL_STANDARD_TARGET,)
DEFAULT_TARGET = INTERNAL_STANDARD_TARGET
PUBLIC_GUI_TARGET = INTERNAL_STANDARD_TARGET
VANILLA95_DIR = Path(__file__).resolve().parent / "vanilla95"
VANILLA95_SKELETON = VANILLA95_DIR / "fo4_vanilla95.xml"
VANILLA95_SKELETON_SHA256 = "b890e2dafa1a5c029a945cbdbf3a8546b7f4c6aab34c481cdf753eca3d8a15a0"
TARGET_LABELS = {
    INTERNAL_STANDARD_TARGET: "Standard95 / Vanilla Fallout 4",
}

# Immutable profile data, external format tools and calibration inputs.
EXPECTED_TOOL_HASHES: Dict[str, str] = {
    "human.json": "8d4eb985de974bb2ff69056dab93b9a9fad047abc71f7a1ce581195bad1881d7",
    "fo4_animation_template.xml": "edb9f978f61a8bc83dade4bfbecd3f3c0a284ab7c5caed84c22e1a991f48070d",
    "skyrim_skeleton.xml": "b3c34687819c34dada4114bd5c94821df7e51fba844e63baa02f2f96d6a6d575",
    "hkxc.exe": "53bb7e65ce22080ac7edf4dcc434eff966266e397e4af00927028bb802981e2c",
    "hkxpack-cli.jar": "393abbbdac009624733388ff671c9cee15207ff1a3356077f709a6b2b954b7c5",
}

EXPECTED_EFFECTIVE_SETTINGS: Dict[str, Any] = {
    "backend": "m3",
    "source": "human",
    "calibration": "vanilla_rest",
    "mapping": "human.json",
    "target": INTERNAL_STANDARD_TARGET,
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _java_executable_name() -> str:
    return "java.exe" if os.name == "nt" else "java"


def resolve_java(explicit=None) -> Path:
    """Resolve the Java executable deterministically without machine assumptions.

    Resolution order:
      1. explicit ``explicit`` argument (programmatic configuration);
      2. ``GENERALIZED_JAVA`` environment variable (full executable path);
      3. ``JAVA_HOME`` environment variable (``JAVA_HOME/bin/java[.exe]``);
      4. the current ``PATH`` via ``shutil.which``.

    No arbitrary directories or hard-coded user paths are searched.  A
    configured-but-missing location raises an actionable error instead of
    silently falling through.
    """
    def checked(path, source: str) -> Path:
        candidate = Path(path).expanduser()
        try:
            is_file = candidate.is_file()
        except OSError as exc:
            raise FileNotFoundError(
                f"Cannot inspect Java executable from {source}: {candidate} ({exc})"
            ) from exc
        if not is_file:
            raise FileNotFoundError(
                f"Java executable from {source} was not found: {candidate}"
            )
        return candidate.resolve()

    if explicit is not None:
        return checked(explicit, "explicit java configuration")
    configured = os.environ.get(JAVA_ENV_VAR, "").strip()
    if configured:
        return checked(configured, f"{JAVA_ENV_VAR} environment variable")
    java_home = os.environ.get("JAVA_HOME", "").strip()
    if java_home:
        return checked(
            Path(java_home) / "bin" / _java_executable_name(),
            "JAVA_HOME environment variable",
        )
    found = shutil.which(_java_executable_name())
    if found:
        return Path(found).resolve()
    raise FileNotFoundError(
        "No Java runtime found. Install Java 25 and either set "
        f"{JAVA_ENV_VAR} to the full path of the java executable, set "
        "JAVA_HOME, or add the Java bin directory to PATH."
    )


@dataclass
class ConversionProfile:
    """Pinned human conversion profile used by the M1 clip runner."""

    name: str
    tool_dir: Path
    java: Path
    expected_tool_hashes: Dict[str, str] = field(default_factory=lambda: dict(EXPECTED_TOOL_HASHES))
    expected_settings: Dict[str, Any] = field(default_factory=lambda: dict(EXPECTED_EFFECTIVE_SETTINGS))
    source_havok_version: str = "hk_2010.2.0-r1"
    target_havok_version: str = "hk_2014.1.0-r1"
    expected_target_track_count: int = 95
    supported_codec_mask_range: Tuple[int, int] = (388, 396)
    accepted_source_track_counts: Tuple[int, ...] = (99, 242)
    accepted_codec_mask_sizes: Tuple[int, ...] = (388, 396, 968)
    track_name_prefix_match_length: int = 99
    max_reasonable_duration_seconds: float = 3600.0
    min_reasonable_frame_interval: float = 1e-6
    max_reasonable_frame_interval: float = 1.0
    annotation_policy: str = "preserve_all_timed_events_on_root_track_v1"
    timing_policy: str = "preserve_source_timing"
    validation_policy: str = "kiss_strong_decode"
    target: str = CANONICAL_HUMAN_TARGET
    source_kind: str = "human"
    java_tool_options: str = "-Xms64m -Xmx512m"
    _vanilla95_only: bool = False
    _converter: Any = field(default=None, repr=False, compare=False)
    _source_skeleton: Any = field(default=None, repr=False, compare=False)

    @property
    def identity(self) -> str:
        return "m1_skyrim_human_to_fo4_human_v1"

    @property
    def layout_id(self) -> str:
        return "internal_standard95"

    @property
    def hkxc_path(self):
        return self.tool_dir / "hkxc.exe"

    @property
    def converter(self):
        if self._converter is None:
            from . import m3
            self._converter = m3
        return self._converter

    @property
    def source_skeleton(self):
        if self._source_skeleton is None:
            self._source_skeleton = self.converter.parse_packfile_skeleton(
                str(self.tool_dir / "skyrim_skeleton.xml")
            )
        return self._source_skeleton

    @property
    def source_skeleton_bones(self):
        return list(self.source_skeleton.bones)

    @property
    def expected_source_havok_version(self) -> str:
        return self.source_havok_version

    def tool_paths(self) -> Dict[str, Path]:
        return {
            name: self.tool_dir / name
            for name in self.expected_tool_hashes
        }

    def verify(self) -> Dict[str, Dict[str, str]]:
        """Verify pinned tools and effective settings before any job runs."""
        report: Dict[str, Dict[str, str]] = {}
        for name, expected in self.expected_tool_hashes.items():
            path = self.tool_dir / name
            if not path.is_file():
                raise FileNotFoundError(f"Profile tool missing: {path}")
            actual = sha256_file(path)
            if actual != expected:
                raise RuntimeError(
                    f"Profile tool hash mismatch for {name}: expected {expected}, got {actual}"
                )
            report[name] = {"path": str(path), "sha256": actual}
        vanilla = VANILLA95_SKELETON
        if not vanilla.is_file():
            raise FileNotFoundError(f"Vanilla95 profile tool missing: {vanilla}")
        actual = sha256_file(vanilla)
        if actual != VANILLA95_SKELETON_SHA256:
            raise RuntimeError(
                f"Vanilla95 profile hash mismatch for fo4_vanilla95.xml: expected "
                f"{VANILLA95_SKELETON_SHA256}, got {actual}"
            )
        report["fo4_vanilla95.xml"] = {"path": str(vanilla), "sha256": actual}
        if not self.java.is_file():
            raise FileNotFoundError(f"Profile Java executable missing: {self.java}")
        report["java"] = {"path": str(self.java), "sha256": sha256_file(self.java)}

        config = dict(EXPECTED_EFFECTIVE_SETTINGS, target=self.target, source=self.source_kind)
        if config != self.expected_settings:
            raise RuntimeError("Profile setting mismatch")
        from .m3.skeleton import parse_packfile_skeleton
        if len(parse_packfile_skeleton(str(VANILLA95_SKELETON)).bones) != self.expected_target_track_count:
            raise RuntimeError("Vanilla95 output profile size mismatch")
        report["effective_settings"] = {"verified": "true"}
        return report

    @property
    def vanilla95_only(self) -> bool:
        """True for the public vanilla-only Standard95 reference boundary."""
        return bool(getattr(self, "_vanilla95_only", False))


@dataclass(frozen=True)
class Reviewed97Profile:
    """Narrow reviewed variant for 97-track body-only Skyrim pose animations.

    Evidence: the six audited pose HKXs and the named 99-track Kiss reference
    show that these 97 tracks are the first 97 bones of the known Skyrim human
    order, omitting only the two camera tracks. This is a reviewed layout for
    these pose assets, not permission for arbitrary 97-track HKXs.
    """

    base: ConversionProfile
    evidence_artifact: Path = POSE_DATA / "97_track_fingerprint.json"
    fingerprint_method: str = "frame0_translation_match_vs_named_99_track_kiss_reference"
    evidence_fixture_names: Tuple[str, ...] = (
        "pose_hedy01",
        "pose_fuwa01",
        "pose_knox06",
        "pose_10gom10",
        "pose_negative_alo01",
        "pose_negative_collya06",
    )
    reviewed_track_count: int = 97
    omitted_track_indices: Tuple[int, ...] = (97, 98)
    omitted_track_names: Tuple[str, ...] = ("Camera3rd [Cam3]", "Camera Control")
    excluded_source_tokens: Tuple[str, ...] = ("sigp226",)
    max_rest_translation_delta: float = 5e-4
    static_component_tolerance: float = 1e-6
    object_dependency_fnis_types: Tuple[str, ...] = ("o",)
    min_fingerprint_matches: int = 76
    allowed_source_sha256: Tuple[str, ...] = (
        "6c1cab50fb18c6512c0b940d56d6e320e77a95ef3f8b99a3f92f46f0d5cb0559",
        "22b29ebfcd95a6f2a79dabe1d3cae265126662b25c7f3ee70121ee5b99716003",
        "4434f5cf277ef5488b5df033021d2a82677b5a96b4e140481c07a2f87237a811",
        "84ea6751aa16d93dbebe3faed98e85758a1eba3b1bff0f75fb7fab95587383f9",
        "a43bcfdec413e8f2f0fc421456f87b27ee116f17b02deb50a9c296a8d6519ff6",
        "da0aa9f63655643ba990799b4b5197b55f5464b41469806a4dfbbf4a23f8cf49",
    )

    @property
    def identity(self) -> str:
        return "m2_reviewed_skyrim_pose97_static_v1"

    @property
    def target(self) -> ConversionProfile:
        # The low-level converter and all tools remain the pinned M1 profile.
        return self.base

    def fingerprint_report(self) -> Dict[str, Any]:
        if not self.evidence_artifact.is_file():
            raise FileNotFoundError(f"Missing reviewed 97-track fingerprint: {self.evidence_artifact}")
        return json.loads(self.evidence_artifact.read_text(encoding="utf-8"))

    def admits_source(self, source_sha256: str, fixture_name: str) -> Tuple[bool, str]:
        """Explicit, conservative gate for a reviewed source identity."""
        if source_sha256.lower() not in {value.lower() for value in self.allowed_source_sha256}:
            return False, "source hash is not in the reviewed 97-track allowlist"
        report = self.fingerprint_report()
        fixture = report["fixtures"].get(fixture_name)
        if fixture is None:
            return False, "source has no recorded fingerprint artifact"
        if fixture["matches"] < self.min_fingerprint_matches:
            return False, "recorded track-order fingerprint is below the reviewed threshold"
        return True, "reviewed 97-track source identity and fingerprint are recorded"


@dataclass(frozen=True)
class StaticTimingPolicy:
    """Opt-in, static-only one-frame normalization policy."""

    identity: str = "static_hold_duplicate_v1"
    hold_basis: str = "source_duration"
    # Quantized spline serialization changes component values by up to
    # ~1.7e-4 in the audited fixture family; this is precision, not motion.
    max_static_component_delta: float = 5e-4
    allowed_source_sha256: Tuple[str, ...] = (
        "22b29ebfcd95a6f2a79dabe1d3cae265126662b25c7f3ee70121ee5b99716003",
        "84ea6751aa16d93dbebe3faed98e85758a1eba3b1bff0f75fb7fab95587383f9",
    )

    def normalized_timing(self, source_frames: int, source_duration: float):
        if source_frames != 1:
            return None
        if not (isinstance(source_duration, (int, float)) and 0.0 < source_duration < float("inf")):
            return None
        return {"frames": 2, "duration": float(source_duration), "frame_interval": float(source_duration)}

def default_profile(target=INTERNAL_STANDARD_TARGET, *, source="human", java=None) -> ConversionProfile:
    """Return the pinned Standard95 profile for one explicit conversion environment.

    ``java`` optionally supplies an explicit Java executable; otherwise the
    deterministic environment/PATH resolution in :func:`resolve_java` is used.
    """
    if target not in TARGET_CHOICES:
        raise ValueError(f"Unknown target profile: {target!r}")
    if source != "human":
        raise ValueError("Only human Skyrim-to-Fallout 4 conversion is supported")
    selected_java = resolve_java(java)
    from .m3.skeleton import parse_packfile_skeleton
    spec = json.loads((TOOLS / "human.json").read_text())
    vanilla = parse_packfile_skeleton(str(VANILLA95_SKELETON))
    expected_count = vanilla.bones.index(spec["profiles"]["standard"]["through"]) + 1
    profile = ConversionProfile(name=f"skyrim_{source}_to_fo4_{target}", tool_dir=TOOLS, java=selected_java,
                                target=target, source_kind=source, expected_target_track_count=expected_count,
                                expected_settings=dict(EXPECTED_EFFECTIVE_SETTINGS,target=target,source=source))
    profile._vanilla95_only = True
    return profile

"""Batch controller and backend adapter for the M5 desktop GUI.

This module is deliberately free of Qt imports so every rule that decides
what the user sees can be tested without a display server.  The Qt window
in app.py is a thin view over AnimationRow and BatchController.

Rules implemented here
----------------------
- Only Generalized.api is called for inspection and conversion.  This
  module never imports retargeting internals.
- One row per source HKX, keyed by its resolved absolute path.  Adding the
  same file twice is a no-op.
- Folder discovery is recursive and limited to .hkx files (case-insensitive).
- A single bad file never stops inspection or conversion of the rest.
- Each conversion writes to a fresh per-animation output directory under the
  chosen output root (stem__NNN), so two sources with the same filename in
  different folders cannot collide.  Existing outputs are never overwritten,
  matching the backend publication guard.
- Cancellation is cooperative.  The batch loop checks a flag before starting
  each item.  An item already inside the backend finishes safely.
"""

from __future__ import annotations

import enum
import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import traceback
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence

from ..api import convert_human, inspect_source
from ..profile import DEFAULT_TARGET, PUBLIC_GUI_TARGET, TARGET_LABELS, resolve_java
from .inspection_worker import (
    DEFAULT_INSPECTION_TIMEOUT,
    InspectionProcess,
    inspect_in_subprocess,
    worker_mode,
)

__all__ = [
    "DEFAULT_TARGET",
    "PUBLIC_GUI_TARGET",
    "TARGET_LABELS",
    "InspectionState",
    "ResultState",
    "RowKind",
    "AnimationRow",
    "BatchController",
    "BackendAdapter",
    "discover_hkx",
    "plan_output_dir",
    "sanitize_stem",
    "map_inspection",
    "map_result",
    "summarize_batch",
    "format_java_error",
]


class InspectionState(str, enum.Enum):
    WAITING = "Waiting"
    INSPECTING = "Inspecting..."
    READY = "Compatible"
    READY_ANIMATION = "Compatible — animation"
    READY_HELD = "Compatible — held pose"
    READY_WITH_NOTE = "Compatible — note"
    READY_POSE97 = "Compatible — 97-track static pose"
    READY_WITH_WARNINGS = "Compatible with warnings"
    EXTENDED = "Extended (experimental)"
    UNSUPPORTED = "Unsupported"
    FAILED = "Inspection failed"
    CANCELLED = "Cancelled"

    def __str__(self) -> str:
        return self.value


class ResultState(str, enum.Enum):
    NOT_RUN = "Not run"
    QUEUED = "Queued"
    CONVERTING = "Converting..."
    SUCCESS = "Success"
    SUCCESS_WITH_WARNINGS = "Success with warnings"
    FAILED_VALIDATION = "Failed validation"
    FAILED = "Conversion failed"
    SKIPPED = "Skipped"
    CANCELLED = "Cancelled"

    def __str__(self) -> str:
        return self.value


class RowKind(str, enum.Enum):
    ORDINARY = "Ordinary"
    EXTENDED = "Extended (experimental)"
    UNKNOWN = "Unknown"

    def __str__(self) -> str:
        return self.value


_UNSUPPORTED_STATUSES = {"INCOMPATIBLE", "UNSUPPORTED_CODEC", "INVALID_TIMING", "UNSUPPORTED_MOTION"}

_INFORMATIONAL_WARNING_PREFIXES = (
    "single-frame clip: transform values are static evidence only",
    "single-frame clip: transform values are constant by definition",
    "static transform data: max absolute component delta",
)


def _split_informational_warnings(warnings: Sequence[str]) -> tuple[List[str], List[str]]:
    notes: List[str] = []
    real: List[str] = []
    for warning in warnings:
        text = str(warning)
        if (
            any(text.startswith(prefix) for prefix in _INFORMATIONAL_WARNING_PREFIXES)
            or "extra source tracks beyond the first" in text
        ):
            notes.append(str(warning))
        else:
            real.append(str(warning))
    return notes, real


def discover_hkx(paths: Iterable[Path | str]) -> List[Path]:
    found: Dict[str, Path] = {}
    for raw in paths:
        candidate = Path(raw).expanduser()
        try:
            candidate = candidate.resolve()
        except OSError:
            candidate = Path(os.path.abspath(str(candidate)))
        if candidate.is_dir():
            for child in sorted(candidate.rglob("*"), key=lambda p: str(p).lower()):
                if child.is_file() and child.suffix.lower() == ".hkx":
                    resolved = child.resolve()
                    found.setdefault(str(resolved), resolved)
        elif candidate.suffix.lower() == ".hkx" and candidate.is_file():
            found.setdefault(str(candidate), candidate)
    return [found[key] for key in sorted(found, key=str.lower)]


_UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9._-]+")


def sanitize_stem(name: str) -> str:
    cleaned = _UNSAFE_CHARS.sub("_", name).strip("._-")
    return cleaned or "animation"


def plan_output_dir(output_root: Path | str, sources: Sequence[Path], used: Optional[set] = None) -> Dict[str, Path]:
    root = Path(output_root).expanduser().resolve()
    planned: Dict[str, Path] = {}
    for source in sources:
        resolved = Path(source).resolve()
        planned[str(resolved)] = root / resolved.name
    return planned


@dataclass
class AnimationRow:
    source: Path
    included: bool = True
    inspection: InspectionState = InspectionState.WAITING
    result: ResultState = ResultState.NOT_RUN
    kind: RowKind = RowKind.UNKNOWN
    track_count: Optional[int] = None
    frame_count: Optional[int] = None
    duration: Optional[float] = None
    profile_identity: Optional[str] = None
    target_layout: Optional[str] = None
    source_kind: str = "human"
    pose97_staged: Optional[str] = None
    pose97_reason: str = ""
    layout_profile: str = ""
    motion_class: Optional[str] = None
    source_format: Optional[str] = None
    source_format_label: Optional[str] = None
    source_pointer_size: Optional[int] = None
    source_endianness: Optional[str] = None
    failure_category: Optional[str] = None
    failure_summary: Optional[str] = None
    specialized_rejection_reason: Optional[str] = None
    warnings: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    reasons: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    output_path: Optional[str] = None
    output_dir: Optional[str] = None
    manifest_path: Optional[str] = None
    output_sha256: Optional[str] = None
    output_track_count: Optional[int] = None
    output_frame_count: Optional[int] = None
    output_duration: Optional[float] = None
    extended_tracks: Dict[str, Any] = field(default_factory=dict)
    validation_summary: str = ""
    result_reason: str = ""
    diagnostics: Dict[str, Any] = field(default_factory=dict)
    raw_inspection: Any = None
    raw_result: Any = None

    @property
    def filename(self) -> str:
        return self.source.name

    @property
    def eligible(self) -> bool:
        return self.included and self.inspection in (
            InspectionState.READY,
            InspectionState.READY_ANIMATION,
            InspectionState.READY_HELD,
            InspectionState.READY_WITH_NOTE,
            InspectionState.READY_POSE97,
            InspectionState.READY_WITH_WARNINGS,
            InspectionState.EXTENDED,
        )

    @property
    def skip_reason(self) -> str:
        if not self.included:
            return "Unchecked."
        if self.inspection == InspectionState.WAITING:
            return "Not inspected yet."
        if self.inspection == InspectionState.INSPECTING:
            return "Inspection in progress."
        if self.inspection == InspectionState.UNSUPPORTED:
            return "Unsupported source file."
        if self.inspection == InspectionState.FAILED:
            return "Inspection failed."
        if self.inspection == InspectionState.CANCELLED:
            return "Cancelled."
        return ""

    @property
    def has_warning_indicator(self) -> bool:
        return bool(self.warnings or self.inspection in (InspectionState.READY_WITH_WARNINGS, InspectionState.UNSUPPORTED, InspectionState.FAILED) or self.result in (ResultState.SUCCESS_WITH_WARNINGS, ResultState.FAILED, ResultState.FAILED_VALIDATION))

    def status_text(self) -> str:
        if self.result != ResultState.NOT_RUN:
            return str(self.result)
        return str(self.inspection)

    def detail_lines(self) -> List[str]:
        lines: List[str] = [f"Source: {self.source}"]
        if self.source_format_label:
            lines.append(f"Source format: {self.source_format_label}")
        elif self.source_format:
            lines.append(f"Source format: {self.source_format}")
        if self.profile_identity:
            lines.append(f"Profile: {self.profile_identity}")
        if self.target_layout:
            lines.append(f"Target layout: {self.target_layout}")
        if self.kind != RowKind.UNKNOWN:
            lines.append(f"Kind: {self.kind.value}")
        if self.motion_class:
            lines.append(f"Motion: {self.motion_class}")
        if self.layout_profile:
            lines.append(f"Layout profile: {self.layout_profile}")
        if self.specialized_rejection_reason:
            lines.append(f"Specialized profile rejection: {self.specialized_rejection_reason}")
        if self.failure_category:
            label = self.failure_summary or self.failure_category
            lines.append(f"Diagnostic: {label} ({self.failure_category})")
        if self.track_count is not None:
            lines.append(f"Source tracks: {self.track_count}")
        if self.frame_count is not None:
            lines.append(f"Source frames: {self.frame_count}")
        if self.duration is not None:
            lines.append(f"Source duration: {self.duration:.3f} s")
        if self.reasons:
            lines.append("")
            lines.append("Inspection reasons:")
            lines.extend(f"  - {item}" for item in self.reasons)
        if self.warnings:
            lines.append("")
            lines.append("Warnings:")
            lines.extend(f"  - {item}" for item in self.warnings)
        if self.notes:
            lines.append("")
            lines.append("Notes:")
            lines.extend(f"  - {item}" for item in self.notes)
        if self.errors:
            lines.append("")
            lines.append("Errors:")
            lines.extend(f"  - {item}" for item in self.errors)
        if self.output_path:
            lines.append("")
            lines.append(f"Output: {self.output_path}")
        if self.output_dir:
            lines.append(f"Output folder: {self.output_dir}")
        if self.output_track_count is not None:
            lines.append(f"Output tracks: {self.output_track_count}")
        if self.output_frame_count is not None:
            lines.append(f"Output frames: {self.output_frame_count}")
        if self.output_duration is not None:
            lines.append(f"Output duration: {self.output_duration:.3f} s")
        if self.validation_summary:
            lines.append(f"Validation: {self.validation_summary}")
        if self.output_sha256:
            lines.append(f"Output SHA-256: {self.output_sha256}")
        if self.manifest_path:
            lines.append(f"Manifest: {self.manifest_path}")
        if self.result_reason:
            lines.append(f"Result detail: {self.result_reason}")
        if self.extended_tracks:
            lines.append("")
            lines.append("Extended tracks:")
            for key in ("mapped_extended_tracks", "unsupported_extended_source_tracks", "omitted_source_tracks", "detected_source_tracks"):
                values = self.extended_tracks.get(key)
                if values:
                    lines.append(f"  {key}: {', '.join(str(v) for v in values)}")
        if self.diagnostics:
            diag = self.diagnostics
            lines.append("")
            lines.append("Process diagnostics:")
            if diag.get("worker_mode"):
                lines.append(f"  Worker: {diag['worker_mode']}")
            if diag.get("returncode") is not None:
                lines.append(f"  Exit code: {diag['returncode']}")
            if diag.get("pid") is not None:
                lines.append(f"  Worker PID: {diag['pid']}")
            if diag.get("timed_out"):
                lines.append(f"  Timed out after: {diag.get('timeout_seconds')} s")
            if diag.get("cancelled"):
                lines.append("  Cancelled by user")
            if diag.get("abnormal"):
                lines.append("  Abnormal worker termination")
            if diag.get("exception"):
                lines.append(f"  Exception: {diag['exception']}")
            if diag.get("stderr"):
                tail = str(diag["stderr"]).strip().splitlines()[-4:]
                lines.extend(f"  stderr: {line}" for line in tail)
        return lines

    def apply_inspection(self, inspection: Any, diagnostics: Optional[Dict[str, Any]] = None) -> None:
        self.raw_inspection = inspection
        if diagnostics:
            self.diagnostics = dict(diagnostics)
        diag = diagnostics or {}
        evidence = getattr(inspection, "evidence", None)
        self.track_count = getattr(evidence, "num_tracks", None)
        self.frame_count = getattr(evidence, "num_frames", None)
        self.duration = getattr(evidence, "duration", None)
        self.profile_identity = getattr(inspection, "profile_identity", None)
        self.target_layout = getattr(inspection, "target_layout", None)
        self.warnings = list(getattr(inspection, "warnings", []) or [])
        self.notes, self.warnings = _split_informational_warnings(self.warnings)
        self.reasons = list(getattr(inspection, "reasons", []) or [])
        self.layout_profile = getattr(evidence, "layout_profile", None) or ""
        self.motion_class = getattr(evidence, "motion_class", None)
        self.source_format = getattr(evidence, "source_format", None)
        self.source_format_label = getattr(evidence, "source_format_label", None)
        self.source_pointer_size = getattr(evidence, "source_pointer_size", None)
        self.source_endianness = getattr(evidence, "source_endianness", None)
        self.failure_category = getattr(evidence, "failure_category", None)
        self.failure_summary = getattr(evidence, "failure_summary", None)
        self.specialized_rejection_reason = getattr(evidence, "specialized_rejection_reason", None)
        layout_reason = getattr(evidence, "layout_reason", "") or ""
        if self.layout_profile == "body_only_97" and layout_reason:
            self.pose97_reason = layout_reason
            if self.motion_class == "static_pose" or self.frame_count == 1:
                note = "Recognized 97-track static pose layout. SAFF will normalize this automatically for Fallout 4 conversion."
            elif self.motion_class == "held_static":
                note = "Recognized 97-track held multi-frame pose below the meaningful motion threshold. SAFF preserves all authored frames."
            else:
                note = "Recognized 97-track body-only moving animation layout. SAFF preserves all authored frames and timing."
            if note not in self.notes:
                self.notes.append(note)
        extended = getattr(evidence, "extended_anatomy", None) or {}
        status_value = str(getattr(inspection, "status", "")).upper()
        status_token = status_value.rsplit(".", 1)[-1]
        if diag.get("cancelled"):
            self.inspection = InspectionState.CANCELLED
            return
        if diag.get("timed_out") or diag.get("abnormal"):
            self.inspection = InspectionState.FAILED
            return
        standard_target = self.target_layout == "internal_standard95"
        if extended and not standard_target:
            self.kind = RowKind.EXTENDED
        elif self.track_count is not None:
            self.kind = RowKind.ORDINARY
        if status_token in _UNSUPPORTED_STATUSES:
            self.inspection = InspectionState.UNSUPPORTED
        elif status_token == "REQUIRES_REVIEW":
            self.inspection = InspectionState.READY_WITH_WARNINGS
        elif status_token == "COMPATIBLE":
            if extended and not standard_target:
                self.inspection = InspectionState.EXTENDED
            elif self.layout_profile == "body_only_97":
                if self.motion_class == "static_pose" or self.frame_count == 1:
                    self.inspection = InspectionState.READY_POSE97
                elif self.motion_class == "held_static":
                    self.inspection = InspectionState.READY_HELD
                else:
                    self.inspection = InspectionState.READY_ANIMATION
            elif self.motion_class == "animation":
                self.inspection = InspectionState.READY_ANIMATION
            elif self.motion_class == "held_static":
                self.inspection = InspectionState.READY_HELD
            elif self.warnings:
                self.inspection = InspectionState.READY_WITH_WARNINGS
            elif self.notes:
                self.inspection = InspectionState.READY_WITH_NOTE
            else:
                self.inspection = InspectionState.READY
        else:
            self.inspection = InspectionState.FAILED

    def apply_result(self, result: Any, manifest_path: Optional[str] = None) -> None:
        self.raw_result = result
        self.output_path = getattr(result, "output_path", None)
        self.output_sha256 = getattr(result, "output_sha256", None)
        raw_warnings = list(getattr(result, "warnings", []) or [])
        result_notes, self.warnings = _split_informational_warnings(raw_warnings)
        for note in result_notes:
            if note not in self.notes:
                self.notes.append(note)
        self.errors = list(getattr(result, "errors", []) or [])
        timing = getattr(result, "output_timing", None) or {}
        if isinstance(timing, dict):
            self.output_track_count = timing.get("tracks")
            self.output_frame_count = timing.get("frames")
            self.output_duration = timing.get("duration")
        extended = getattr(result, "extended_tracks", None)
        if isinstance(extended, dict) and extended:
            self.extended_tracks = extended
            if extended.get("mapped_extended_tracks") or extended.get("unsupported_extended_source_tracks"):
                self.kind = RowKind.EXTENDED
        provenance = getattr(result, "provenance", None) or {}
        if manifest_path:
            self.manifest_path = manifest_path
        elif isinstance(provenance, dict) and provenance.get("manifest_path"):
            self.manifest_path = str(provenance["manifest_path"])
        validation = getattr(result, "validation", []) or []
        passed = sum(1 for item in validation if getattr(item, "passed", False))
        self.validation_summary = f"{passed}/{len(validation)} checks passed"
        status = str(getattr(result, "status", "") or "").lower()
        success = bool(getattr(result, "success", False))
        if success:
            self.result = ResultState.SUCCESS_WITH_WARNINGS if self.warnings else ResultState.SUCCESS
        elif status == "failed_validation":
            self.result = ResultState.FAILED_VALIDATION
        else:
            self.result = ResultState.FAILED
            if status == "rejected_preflight" and not any("preflight" in item.lower() for item in self.errors):
                self.errors.append("Conversion was rejected during preflight. See inspection reasons.")

    def mark_skipped(self, reason: str) -> None:
        self.result = ResultState.SKIPPED
        self.result_reason = reason
        if reason and reason not in self.reasons:
            self.reasons.append(reason)

    def mark_cancelled(self) -> None:
        self.result = ResultState.CANCELLED

    def mark_failed(self, message: str) -> None:
        self.result = ResultState.FAILED
        self.result_reason = message
        if message not in self.errors:
            self.errors.append(message)


def map_inspection(inspection: Any) -> InspectionState:
    probe = AnimationRow(source=Path("probe.hkx"))
    probe.apply_inspection(inspection)
    return probe.inspection


def map_result(result: Any) -> ResultState:
    probe = AnimationRow(source=Path("probe.hkx"))
    probe.apply_result(result)
    return probe.result


def format_java_error(exc: BaseException, java_override: Optional[str] = None) -> str:
    lines = ["Java 25 is required to pack and unpack HKX files.", "", f"Detected problem: {exc}"]
    if java_override:
        lines.append(f"Configured Java executable: {java_override}")
    lines.extend(["", "Fix one of the following ways:", "  1. Install Java 25, then restart the application.", "  2. Or use Advanced settings in this window to choose the java.exe file.", "  3. Or set the GENERALIZED_JAVA environment variable to the full path of java.exe.", "  4. Or set JAVA_HOME to the Java installation folder, or add its bin folder to PATH."])
    return "\n".join(lines)


def summarize_batch(rows: Sequence[AnimationRow]) -> Dict[str, Any]:
    counts: Dict[str, int] = {}
    for row in rows:
        key = str(row.result)
        counts[key] = counts.get(key, 0) + 1
    return {"total": len(rows), "counts": counts, "succeeded": counts.get(str(ResultState.SUCCESS), 0) + counts.get(str(ResultState.SUCCESS_WITH_WARNINGS), 0), "failed": counts.get(str(ResultState.FAILED), 0) + counts.get(str(ResultState.FAILED_VALIDATION), 0), "skipped": counts.get(str(ResultState.SKIPPED), 0), "cancelled": counts.get(str(ResultState.CANCELLED), 0), "not_run": counts.get(str(ResultState.NOT_RUN), 0)}


class BackendAdapter:
    def __init__(self, target: str = PUBLIC_GUI_TARGET, java_path: Optional[str] = None, session_dir: Optional[Path] = None, inspect_fn: Callable = None, convert_fn: Callable = convert_human, isolated_inspection: bool = True, inspection_timeout: float = DEFAULT_INSPECTION_TIMEOUT, checkpoint: Optional[Callable[[str], None]] = None) -> None:
        self.target = target
        self.java_path = java_path
        self._inspect_fn = inspect_fn or inspect_source
        self._convert_fn = convert_fn
        self.isolated_inspection = isolated_inspection
        self.inspection_timeout = float(inspection_timeout)
        self._checkpoint = checkpoint or (lambda _event: None)
        self._session_root = Path(session_dir) if session_dir else Path(tempfile.mkdtemp(prefix="generalized-gui-"))
        self._inspect_count = 0
        self._inspection_lock = threading.RLock()
        self._active_inspection: Optional[InspectionProcess] = None

    @property
    def session_dir(self) -> Path:
        return self._session_root

    @property
    def profile_kwargs(self) -> Dict[str, Any]:
        return {"target": self.target}

    def inspect(self, source: Path):
        self._inspect_count += 1
        inspect_dir = self._session_root / "inspect" / f"{self._inspect_count:04d}"
        inspect_dir.mkdir(parents=True, exist_ok=True)
        if self.isolated_inspection:
            return self._run_isolated(source, inspect_dir, target=self.target, source_kind="human")
        return self._inspect_fn(source, inspect_dir, **self.profile_kwargs)

    def _run_isolated(self, source: Path, inspect_dir: Path, *, target: Optional[str], source_kind: str):
        process = InspectionProcess(
            source,
            inspect_dir,
            target=target,
            source_kind=source_kind,
            timeout=self.inspection_timeout,
            checkpoint=self._checkpoint,
        )
        with self._inspection_lock:
            self._active_inspection = process
        try:
            process.start()
            return process.wait()
        finally:
            with self._inspection_lock:
                if self._active_inspection is process:
                    self._active_inspection = None

    def cancel_inspection(self) -> bool:
        with self._inspection_lock:
            process = self._active_inspection
        if process is None:
            return False
        return process.request_cancel()

    def shutdown_inspection(self) -> bool:
        return self.cancel_inspection()

    def convert(self, source: Path, output_dir: Path, manifest_path: Path, *, work_root: Optional[Path] = None, output_filename: Optional[str] = None):
        return self._convert_fn(
            source,
            output_dir,
            target=self.target,
            manifest_path=manifest_path,
            work_root=work_root,
            output_filename=output_filename,
        )

    def convert_pose97(self, staged: Path, output_dir: Path, manifest_path: Path, *, work_root: Optional[Path] = None, output_filename: Optional[str] = None):
        return self._convert_fn(
            staged,
            output_dir,
            target=self.target,
            manifest_path=manifest_path,
            allow_reviewed_pose97=True,
            work_root=work_root,
            output_filename=output_filename,
        )


class BatchController:
    def __init__(self, adapter: Optional[BackendAdapter] = None, log: Optional[Callable[[str], None]] = None, checkpoint: Optional[Callable[[str], None]] = None) -> None:
        self.adapter = adapter or BackendAdapter()
        self._log = log or (lambda _message: None)
        self._checkpoint = checkpoint or (lambda _event: None)
        self.rows: List[AnimationRow] = []
        self._by_path: Dict[str, AnimationRow] = {}
        self.output_root: Optional[Path] = None
        self._cancel_event = threading.Event()
        self._running = False
        self._running_mode: Optional[str] = None

    def add_paths(self, paths: Iterable[Path | str]) -> List[AnimationRow]:
        added: List[AnimationRow] = []
        for resolved in discover_hkx(paths):
            key = str(resolved)
            if key in self._by_path:
                continue
            row = AnimationRow(source=resolved)
            self.rows.append(row)
            self._by_path[key] = row
            added.append(row)
            self._log(f"Added {resolved}")
        return added

    def remove_rows(self, rows: Iterable[AnimationRow]) -> None:
        doomed = {id(row) for row in rows}
        self.rows = [row for row in self.rows if id(row) not in doomed]
        self._by_path = {str(row.source): row for row in self.rows}

    def clear(self) -> None:
        self.rows.clear()
        self._by_path.clear()

    def set_included(self, row: AnimationRow, included: bool) -> None:
        row.included = included

    def set_all_included(self, included: bool) -> None:
        for row in self.rows:
            row.included = included

    def select_all_eligible(self) -> None:
        for row in self.rows:
            if row.inspection in (
                InspectionState.READY,
                InspectionState.READY_ANIMATION,
                InspectionState.READY_HELD,
                InspectionState.READY_WITH_NOTE,
                InspectionState.READY_POSE97,
                InspectionState.READY_WITH_WARNINGS,
                InspectionState.EXTENDED,
            ):
                row.included = True

    @property
    def target(self) -> str:
        return self.adapter.target

    def set_target(self, target: str) -> None:
        if target not in TARGET_LABELS:
            raise ValueError(f"Unknown target profile: {target!r}")
        self.adapter.target = target
        self._log(f"Target profile set to {target} ({TARGET_LABELS[target]})")

    def set_output_root(self, path: Path | str) -> Path:
        root = Path(path).expanduser().resolve()
        root.mkdir(parents=True, exist_ok=True)
        self.output_root = root
        self._log(f"Output folder set to {root}")
        return root

    def set_java(self, java_path: Optional[str]) -> None:
        if java_path:
            resolved = resolve_java(java_path)
            os.environ["GENERALIZED_JAVA"] = str(resolved)
            self.adapter.java_path = str(resolved)
            self._log(f"Java set explicitly to {resolved}")
        else:
            os.environ.pop("GENERALIZED_JAVA", None)
            self.adapter.java_path = None
            self._log("Java selection cleared; backend environment resolution will be used.")

    def resolved_java(self) -> Optional[Path]:
        try:
            return resolve_java(self.adapter.java_path)
        except Exception:
            return None

    def eligible_rows(self) -> List[AnimationRow]:
        return [row for row in self.rows if row.eligible]

    def ineligible_checked_rows(self) -> List[AnimationRow]:
        return [row for row in self.rows if row.included and not row.eligible]

    def plan_outputs(self, rows: Optional[Sequence[AnimationRow]] = None) -> Dict[str, Path]:
        if self.output_root is None:
            raise ValueError("Choose an output folder before conversion.")
        targets = list(rows) if rows is not None else self.eligible_rows()
        return plan_output_dir(self.output_root, [row.source for row in targets])

    @property
    def cancel_requested(self) -> bool:
        return self._cancel_event.is_set()

    def request_cancel(self) -> None:
        self._cancel_event.set()
        mode = self._running_mode
        if mode == "inspection":
            self._log("Inspection cancellation requested; terminating active inspection worker.")
            self.adapter.cancel_inspection()
        elif mode == "conversion":
            self._log("Cancellation requested. The current conversion will stop at a safe point.")
        else:
            self._log("Cancellation requested.")

    def reset_cancel(self) -> None:
        self._cancel_event.clear()

    @property
    def running(self) -> bool:
        return self._running

    @property
    def running_mode(self) -> Optional[str]:
        return self._running_mode

    def inspect_rows(self, rows: Sequence[AnimationRow], on_row: Optional[Callable[[AnimationRow], None]] = None) -> None:
        todo = list(rows)
        if self._running:
            raise RuntimeError("A batch is already running.")
        self.reset_cancel()
        self._running = True
        self._running_mode = "inspection"
        self._log(f"Inspection worker mode: {worker_mode()} (timeout {self.adapter.inspection_timeout:g} s)")
        try:
            for row in todo:
                self._checkpoint(f"next_row_begin:{row.source.name}")
                if self._cancel_event.is_set():
                    row.inspection = InspectionState.CANCELLED
                    self._log(f"Inspection cancelled before starting {row.source.name}.")
                    if on_row:
                        on_row(row)
                    continue
                row.inspection = InspectionState.INSPECTING
                if on_row:
                    on_row(row)
                try:
                    inspection = self.adapter.inspect(row.source)
                    diagnostics = None
                    if isinstance(inspection, tuple) and len(inspection) == 2:
                        inspection, diagnostics = inspection
                    if diagnostics:
                        self._checkpoint(
                            f"worker_result_received:{row.source.name}:rc={diagnostics.get('returncode')}:pid={diagnostics.get('pid')}"
                        )
                    row.apply_inspection(inspection, diagnostics=diagnostics)
                    self._checkpoint(f"row_applied:{row.source.name}:{row.inspection}")
                    diag = row.diagnostics or {}
                    if diag.get("cancelled"):
                        self._log(f"Inspection cancelled for {row.source.name} (worker={diag.get('worker_mode')}).")
                    elif diag.get("timed_out"):
                        self._log(f"Inspection worker timed out for {row.source.name} after {diag.get('timeout_seconds')} s (worker={diag.get('worker_mode')}).")
                    elif diag.get("abnormal"):
                        self._log(f"Inspection worker abnormal termination for {row.source.name}: exit {diag.get('returncode')} (worker={diag.get('worker_mode')}).")
                    elif diag.get("returncode") is not None:
                        self._log(f"Inspection worker exited rc={diag.get('returncode')} for {row.source.name} (worker={diag.get('worker_mode')}).")
                    if row.inspection == InspectionState.UNSUPPORTED and getattr(inspection, "evidence", None) and getattr(inspection.evidence, "num_tracks", None) == 97:
                        try:
                            from .pose97_adapter import classify_pose97
                            admitted, reason, info = classify_pose97(inspection, row.source)
                            row.pose97_reason = reason
                            if admitted:
                                row.inspection = InspectionState.READY_POSE97
                                row.kind = RowKind.ORDINARY
                                row.reasons = [reason]
                                note = "Recognized 97-track static pose layout. SAFF will normalize this automatically for Fallout 4 conversion."
                                if note not in row.notes:
                                    row.notes.append(note)
                        except Exception:
                            self._log(traceback.format_exc())
                    self._checkpoint(f"row_classified:{row.source.name}:{row.inspection}")
                    self._log(f"Inspected {row.source.name}: {row.inspection} ({row.track_count} tracks)")
                except FileNotFoundError as exc:
                    row.inspection = InspectionState.FAILED
                    row.errors.append(format_java_error(exc, self.adapter.java_path))
                    self._log(traceback.format_exc())
                except Exception as exc:
                    row.inspection = InspectionState.FAILED
                    row.errors.append(f"{type(exc).__name__}: {exc}")
                    self._log(traceback.format_exc())
                if on_row:
                    self._checkpoint(f"signal_row_emit_begin:{row.source.name}")
                    on_row(row)
                    self._checkpoint(f"signal_row_emit_end:{row.source.name}")
        finally:
            self._running = False
            self._running_mode = None

    def inspect_all(self, on_row: Optional[Callable[[AnimationRow], None]] = None) -> None:
        self.inspect_rows(list(self.rows), on_row=on_row)

    def convert_rows(self, rows: Sequence[AnimationRow], on_row: Optional[Callable[[AnimationRow], None]] = None, on_progress: Optional[Callable[[int, int, AnimationRow], None]] = None) -> Dict[str, Any]:
        if self.output_root is None:
            raise ValueError("Choose an output folder before conversion.")
        if self._running:
            raise RuntimeError("A conversion batch is already running.")
        todo = list(rows)
        plans = plan_output_dir(self.output_root, [row.source for row in todo])
        work_root = self.adapter.session_dir / "work"
        work_root.mkdir(parents=True, exist_ok=True)
        manifest_dir = self.adapter.session_dir / "manifests"
        manifest_dir.mkdir(parents=True, exist_ok=True)
        self._running = True
        self._running_mode = "conversion"
        self.reset_cancel()
        total = len(todo)
        seen_output_names: Dict[str, str] = {}
        try:
            for index, row in enumerate(todo, start=1):
                if self._cancel_event.is_set():
                    row.mark_cancelled()
                    self._log(f"Cancelled {row.source.name} (not started).")
                    if on_row:
                        on_row(row)
                    continue
                if not row.eligible:
                    row.mark_skipped(row.skip_reason or "Not eligible.")
                    self._log(f"Skipped {row.source.name}: {row.skip_reason}")
                    if on_row:
                        on_row(row)
                    if on_progress:
                        on_progress(index, total, row)
                    continue
                output_path = plans[str(row.source)]
                row.output_dir = str(self.output_root)
                name_key = output_path.name.casefold()
                if name_key in seen_output_names:
                    reason = f"Duplicate output filename in this batch: {output_path.name} (already selected from {seen_output_names[name_key]})."
                    row.mark_skipped(reason)
                    self._log(f"Skipped {row.source.name}: {reason}")
                    if on_row:
                        on_row(row)
                    if on_progress:
                        on_progress(index, total, row)
                    continue
                seen_output_names[name_key] = row.source.name
                if output_path.exists():
                    reason = f"Output already exists and was not overwritten: {output_path}"
                    row.mark_skipped(reason)
                    self._log(f"Skipped {row.source.name}: {reason}")
                    if on_row:
                        on_row(row)
                    if on_progress:
                        on_progress(index, total, row)
                    continue
                row.result = ResultState.CONVERTING
                if on_row:
                    on_row(row)
                if on_progress:
                    on_progress(index, total, row)
                manifest_path = manifest_dir / f"{index:04d}_{sanitize_stem(row.source.stem)}_{uuid.uuid4().hex[:8]}.manifest.json"
                pose97_work_dir: Optional[Path] = None
                try:
                    convert_source = row.source
                    row.pose97_staged = None
                    if row.pose97_reason and "Reviewed 97-track static pose" in row.pose97_reason:
                        from .pose97_adapter import stage_named_pose
                        pose97_work_dir = work_root / f"pose97_{index:04d}_{sanitize_stem(row.source.stem)}_{uuid.uuid4().hex[:8]}"
                        staged, provenance = stage_named_pose(row.raw_inspection, row.source, pose97_work_dir)
                        convert_source = staged
                        row.pose97_staged = str(staged)
                        self._log(f"Normalized reviewed 97-track pose {row.source.name}: {provenance}")
                    if row.pose97_staged:
                        result = self.adapter.convert_pose97(convert_source, self.output_root, manifest_path, work_root=work_root, output_filename=row.source.name)
                    else:
                        result = self.adapter.convert(convert_source, self.output_root, manifest_path, work_root=work_root, output_filename=row.source.name)
                    if row.pose97_staged and row.source_format and isinstance(getattr(result, "provenance", None), dict):
                        # The reviewed single-frame 97-track preparation stages an
                        # amd64 named source before conversion.  Keep that prepared
                        # input format but expose the detected user source format
                        # (LE/SE) as the manifest source_format.
                        evidence = getattr(row.raw_inspection, "evidence", None)
                        prepared = result.provenance.get("source_format") or {}
                        result.provenance["prepared_source_format"] = prepared
                        result.provenance["original_source"] = {
                            "path": str(row.source),
                            "sha256": getattr(evidence, "source_fingerprint_sha256", None),
                        }
                        result.provenance["source_format"] = {
                            "format": row.source_format,
                            "label": row.source_format_label,
                            "pointer_size": row.source_pointer_size,
                            "endianness": row.source_endianness,
                            "file_version": getattr(evidence, "source_file_version", None),
                            "contents_version": getattr(evidence, "source_contents_version", None),
                            "layout_rules": list(getattr(evidence, "source_layout_rules", []) or []),
                            "magic": getattr(evidence, "source_magic", None),
                            "magic_valid": getattr(evidence, "source_magic_valid", None),
                            "prepared_source_format": prepared.get("format"),
                            "prepared_source_pointer_size": prepared.get("pointer_size"),
                        }
                        if isinstance(getattr(result, "source_timing", None), dict):
                            result.source_timing["source_format"] = row.source_format
                            result.source_timing["source_format_label"] = row.source_format_label
                            result.source_timing["source_pointer_size"] = row.source_pointer_size
                            result.source_timing["source_endianness"] = row.source_endianness
                            result.source_timing["prepared_source_format"] = prepared.get("format")
                        if Path(manifest_path).is_file():
                            from ..clip_job import write_result
                            write_result(result, manifest_path)
                    row.apply_result(result, manifest_path=str(manifest_path))
                    self._log(f"Converted {row.source.name}: {row.result} output={row.output_path}")
                    if result.success:
                        work_paths = getattr(result, "work_paths", None) or {}
                        if isinstance(work_paths, dict):
                            self._cleanup_temp_dir(work_paths.get("work_dir"))
                        self._cleanup_temp_dir(pose97_work_dir)
                        self._log(f"Cleaned temporary workspace for {row.source.name}.")
                except FileExistsError as exc:
                    row.mark_failed(f"Output already exists and was not overwritten. {exc}")
                    self._log(traceback.format_exc())
                except FileNotFoundError as exc:
                    row.mark_failed(format_java_error(exc, self.adapter.java_path))
                    self._log(traceback.format_exc())
                except Exception as exc:
                    row.mark_failed(f"{type(exc).__name__}: {exc}")
                    self._log(traceback.format_exc())
                if on_row:
                    on_row(row)
                if on_progress:
                    on_progress(index, total, row)
        finally:
            self._running = False
            self._running_mode = None
        return self.batch_summary(todo)

    def _cleanup_temp_dir(self, path: Optional[Path | str]) -> None:
        if not path:
            return
        try:
            candidate = Path(path).resolve()
            session = self.adapter.session_dir.resolve()
            if candidate == session or session not in candidate.parents:
                return
            if candidate.exists():
                shutil.rmtree(candidate, ignore_errors=True)
        except OSError:
            pass

    def batch_summary(self, rows: Optional[Sequence[AnimationRow]] = None) -> Dict[str, Any]:
        summary = summarize_batch(list(rows) if rows is not None else list(self.rows))
        summary["target"] = self.target
        summary["output_root"] = str(self.output_root) if self.output_root else None
        return summary

    def write_batch_summary(self, path: Path | str) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {"generated_by": "Generalized.gui", "target": self.target, "output_root": str(self.output_root) if self.output_root else None, "summary": summarize_batch(self.rows), "rows": [{"source": str(row.source), "inspection": str(row.inspection), "result": str(row.result), "kind": str(row.kind), "source_format": row.source_format, "source_format_label": row.source_format_label, "source_pointer_size": row.source_pointer_size, "source_endianness": row.source_endianness, "failure_category": row.failure_category, "specialized_rejection_reason": row.specialized_rejection_reason, "output_path": row.output_path, "output_dir": row.output_dir, "manifest_path": row.manifest_path, "output_sha256": row.output_sha256, "warnings": row.warnings, "errors": row.errors} for row in self.rows]}
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return target

"""Structured records for the M1 single-clip conversion boundary.

These records deliberately contain no OStim, FNIS, NAF, actor-pair or
pack-specific fields.  Higher-level adapters own that interpretation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class SourceAsset:
    """Identity of one explicitly supplied source HKX."""

    path: str
    sha256: str
    size: int
    mtime_ns: int
    original_filename: str
    identity: str


@dataclass(frozen=True)
class CheckResult:
    """One validation or preflight check with a machine-readable outcome."""

    name: str
    passed: bool
    detail: str = ""
    severity: str = "error"  # "error" or "warning"


@dataclass(frozen=True)
class ClipJob:
    """An isolated, explicit request to convert one clip."""

    source: SourceAsset
    profile_identity: str
    work_dir: str
    inspection_dir: str
    inputs_dir: str
    intermediate_dir: str
    validation_dir: str
    temp_dir: str
    output_path: str
    staged_source_path: str
    annotation_policy: str
    timing_policy: str


@dataclass
class ConvertedClip:
    """Result record for one clip job, successful or failed."""

    success: bool
    status: str = "pending"
    source: Optional[SourceAsset] = None
    profile_identity: Optional[str] = None
    tool_identities: Dict[str, str] = field(default_factory=dict)
    effective_settings: Dict[str, Any] = field(default_factory=dict)
    work_paths: Dict[str, str] = field(default_factory=dict)
    source_timing: Dict[str, Any] = field(default_factory=dict)
    output_timing: Dict[str, Any] = field(default_factory=dict)
    output_path: Optional[str] = None
    output_sha256: Optional[str] = None
    validation: List[CheckResult] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    omitted_features: List[str] = field(default_factory=list)
    normalization_policy: Optional[str] = None
    provenance: Dict[str, Any] = field(default_factory=dict)
    extended_tracks: Dict[str, Any] = field(default_factory=dict)
    errors: List[str] = field(default_factory=list)

    def failed_checks(self) -> List[CheckResult]:
        return [c for c in self.validation if not c.passed and c.severity == "error"]


def check(name: str, passed: bool, detail: str = "", severity: str = "error") -> CheckResult:
    return CheckResult(name=name, passed=bool(passed), detail=str(detail), severity=severity)


def as_dict(record: Any) -> Dict[str, Any]:
    """Convert a dataclass record (nested) into JSON-serializable data."""
    import dataclasses

    if dataclasses.is_dataclass(record) and not isinstance(record, type):
        return {f.name: as_dict(getattr(record, f.name)) for f in dataclasses.fields(record)}
    if isinstance(record, dict):
        return {str(k): as_dict(v) for k, v in record.items()}
    if isinstance(record, (list, tuple)):
        return [as_dict(v) for v in record]
    if isinstance(record, (str, int, float, bool)) or record is None:
        return record
    return str(record)

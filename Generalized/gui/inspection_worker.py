"""Out-of-process inspection runner for the desktop GUI.

Native codec or Qt heap corruption can terminate a Python process without
raising an exception.  Running each inspection in a short-lived child process
keeps that failure contained to one row: the GUI parent receives a structured
record with the child exit code and stderr, and continues the batch.

The worker dispatch is packaging-aware:
- source/development mode: python -B -m Generalized.gui --inspection-worker <payload>
- frozen/PyInstaller mode: <SkyrimToFO4Converter.exe> --inspection-worker <payload>

In frozen mode sys.executable is the GUI executable, so passing Python flags
like -B -m would relaunch the GUI.  The private argument is detected by the
application entry point before Qt or MainWindow is constructed.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from ..api import inspect_source
from ..inspect_clip import CompatibilityStatus, InspectionEvidence, ClipInspection
from ..subprocess_helpers import hidden_console_kwargs

DEFAULT_INSPECTION_TIMEOUT = 300.0
_CANCEL_GRACE_SECONDS = 1.0
_POLL_SECONDS = 0.05
_WORKER_ARG = "--inspection-worker"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def worker_mode() -> str:
    return "frozen-executable" if is_frozen() else "source-python"


def worker_command(payload_path: Path | str, *, root: Optional[Path] = None) -> list[str]:
    """Return the worker command for the current execution environment."""
    if is_frozen():
        return [sys.executable, _WORKER_ARG, str(payload_path)]
    root = Path(root) if root else Path(__file__).resolve().parents[2]
    return [
        sys.executable,
        "-B",
        "-m",
        "Generalized.gui",
        _WORKER_ARG,
        str(payload_path),
    ]


def _failure(
    status: str,
    reason: str,
    *,
    command=None,
    returncode=None,
    stdout="",
    stderr="",
    extra: Optional[Dict[str, Any]] = None,
):
    evidence = InspectionEvidence()
    evidence.xml_path = None
    diagnostics: Dict[str, Any] = {
        "command": command,
        "returncode": returncode,
        "stdout": stdout[-4000:],
        "stderr": stderr[-4000:],
        "worker_mode": worker_mode(),
    }
    if extra:
        diagnostics.update(extra)
    return (
        ClipInspection(
            status=status,
            reasons=[reason],
            evidence=evidence,
            warnings=[],
            profile_identity=None,
            target_layout=None,
        ),
        diagnostics,
    )


def _write_result(result_path: Path, record: Dict[str, Any]) -> None:
    result_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = result_path.with_suffix(result_path.suffix + ".tmp")
    temporary.write_text(json.dumps(record, indent=2), encoding="utf-8")
    os.replace(temporary, result_path)


def run_inspection_child(payload_path: str) -> int:
    """Entry point executed inside the isolated child process."""
    payload_file = Path(payload_path)
    try:
        payload = json.loads(payload_file.read_text(encoding="utf-8"))
    except BaseException as exc:
        # No payload path means there is nowhere structured to report to.
        try:
            print(f"Inspection worker could not read payload: {type(exc).__name__}: {exc}", file=sys.stderr)
        except Exception:
            pass
        return 2

    result_path = Path(payload["result_path"])
    try:
        source_name = Path(payload["source"]).name.casefold()
        # Fault injection is selftest-only.  It is honored only when the
        # explicit selftest mode marker is present, so a normal user
        # environment cannot accidentally trigger hangs or abnormal exits.
        selftest_mode = os.environ.get("SAFF_SELFTEST_MODE", "").strip() == "1"
        hang_for = os.environ.get("GENERALIZED_TEST_HANG_INSPECTION", "")
        abnormal_for = os.environ.get("GENERALIZED_TEST_ABNORMAL_FOR", "")
        # Honor fault injection when explicitly requested by selftest mode or
        # by the legacy fault variables used by the qualification tests.
        if selftest_mode or hang_for or abnormal_for:
            if hang_for and (hang_for == "1" or hang_for.casefold() in source_name):
                time.sleep(120.0)
            if abnormal_for and abnormal_for.casefold() in source_name:
                os._exit(42)
        inspection = inspect_source(
            payload["source"],
            payload["inspect_dir"],
            target=payload.get("target"),
            source_kind=payload.get("source_kind", "human"),
            profile=None,
        )
        record = {
            "ok": True,
            "status": inspection.status.value,
            "reasons": inspection.reasons,
            "warnings": inspection.warnings,
            "profile_identity": inspection.profile_identity,
            "target_layout": inspection.target_layout,
            "evidence": {
                "hkx_class": inspection.evidence.hkx_class,
                "classes": inspection.evidence.classes,
                "havok_version": inspection.evidence.havok_version,
                "num_tracks": inspection.evidence.num_tracks,
                "num_frames": inspection.evidence.num_frames,
                "duration": inspection.evidence.duration,
                "frame_interval": inspection.evidence.frame_interval,
                "block_duration": inspection.evidence.block_duration,
                "blend_hint": inspection.evidence.blend_hint,
                "track_names": inspection.evidence.track_names[:400],
                "annotation_count": inspection.evidence.annotation_count,
                "float_tracks": inspection.evidence.float_tracks,
                "codec_mask_quant": inspection.evidence.codec_mask_quant,
                "max_transform_delta": inspection.evidence.max_transform_delta,
                "all_finite": inspection.evidence.all_finite,
                "static_evidence": inspection.evidence.static_evidence,
                "extended_anatomy": inspection.evidence.extended_anatomy,
                "motion_class": inspection.evidence.motion_class,
                "motion_summary": inspection.evidence.motion_summary,
                "layout_profile": inspection.evidence.layout_profile,
                "layout_reason": inspection.evidence.layout_reason,
                "raw_status": inspection.evidence.raw_status,
                "raw_reasons": inspection.evidence.raw_reasons,
                "source_fingerprint_sha256": inspection.evidence.source_fingerprint_sha256,
                "xml_path": inspection.evidence.xml_path,
                "source_format": inspection.evidence.source_format,
                "source_format_label": inspection.evidence.source_format_label,
                "source_pointer_size": inspection.evidence.source_pointer_size,
                "source_endianness": inspection.evidence.source_endianness,
                "source_file_version": inspection.evidence.source_file_version,
                "source_contents_version": inspection.evidence.source_contents_version,
                "source_layout_rules": inspection.evidence.source_layout_rules,
                "source_magic": inspection.evidence.source_magic,
                "source_magic_valid": inspection.evidence.source_magic_valid,
                "failure_category": inspection.evidence.failure_category,
                "failure_summary": inspection.evidence.failure_summary,
                "failure_detail": inspection.evidence.failure_detail,
                "specialized_profile": inspection.evidence.specialized_profile,
                "specialized_rejection_reason": inspection.evidence.specialized_rejection_reason,
                "specialized_rejection_detail": inspection.evidence.specialized_rejection_detail,
            },
            "diagnostics": {
                "worker_mode": worker_mode(),
                "pid": os.getpid(),
            },
        }
    except BaseException as exc:
        record = {
            "ok": False,
            "status": "INCOMPATIBLE",
            "reasons": [f"{type(exc).__name__}: {exc}"],
            "warnings": [],
            "profile_identity": None,
            "target_layout": None,
            "evidence": {},
            "diagnostics": {
                "exception": f"{type(exc).__name__}: {exc}",
                "worker_mode": worker_mode(),
                "pid": os.getpid(),
            },
        }
    try:
        _write_result(result_path, record)
    except BaseException as exc:
        try:
            print(f"Inspection worker could not write result: {type(exc).__name__}: {exc}", file=sys.stderr)
        except Exception:
            pass
        return 3
    return 0


class InspectionProcess:
    """One isolated inspection worker with active cancellation and timeout."""

    def __init__(
        self,
        source: Path,
        inspect_dir: Path,
        *,
        target: Optional[str] = None,
        source_kind: str = "human",
        root: Optional[Path] = None,
        timeout: float = DEFAULT_INSPECTION_TIMEOUT,
        checkpoint=None,
    ) -> None:
        self.source = Path(source).resolve()
        self.inspect_dir = Path(inspect_dir)
        self.inspect_dir.mkdir(parents=True, exist_ok=True)
        self.target = target
        self.source_kind = source_kind
        self.root = Path(root) if root else Path(__file__).resolve().parents[2]
        self.timeout = float(timeout) if timeout is not None else DEFAULT_INSPECTION_TIMEOUT
        self._checkpoint = checkpoint or (lambda _event: None)
        self.mode = worker_mode()
        self._lock = threading.RLock()
        self._process: Optional[subprocess.Popen] = None
        self._cancel_requested = False
        self._cancel_event = threading.Event()
        self._started_at: Optional[float] = None
        self._started = False
        token = f"{self.source.stem}_{os.getpid()}_{time.monotonic_ns()}"
        self.payload_path = self.inspect_dir / f"{token}.job.json"
        self.result_path = self.inspect_dir / f"{token}.result.json"
        self.command = worker_command(self.payload_path, root=self.root)
        self._payload = {
            "source": str(self.source),
            "inspect_dir": str(self.inspect_dir.resolve()),
            "target": target,
            "source_kind": source_kind,
            "result_path": str(self.result_path.resolve()),
        }

    @property
    def pid(self) -> Optional[int]:
        process = self._process
        return process.pid if process is not None else None

    @property
    def running(self) -> bool:
        process = self._process
        return process is not None and process.poll() is None

    def start(self) -> "InspectionProcess":
        if self._cancel_event.is_set():
            return self
        self.payload_path.write_text(json.dumps(self._payload, indent=2), encoding="utf-8")
        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        if self.mode == "source-python":
            env["PYTHONPATH"] = str(self.root) + (
                os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
            )
        with self._lock:
            self._process = subprocess.Popen(
                self.command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
                **hidden_console_kwargs(),
            )
            self._started_at = time.monotonic()
            self._started = True
        return self

    def request_cancel(self) -> bool:
        """Request immediate cancellation; called from the GUI thread."""
        with self._lock:
            process = self._process
        if process is None:
            self._cancel_requested = True
            self._cancel_event.set()
            return False
        if process.poll() is not None:
            self._cancel_event.set()
            return False
        self._cancel_requested = True
        self._cancel_event.set()
        try:
            process.terminate()
        except OSError:
            pass
        return True

    def _terminate_process(self, process: Optional[subprocess.Popen]) -> None:
        if process is None:
            return
        if process.poll() is not None:
            return
        try:
            process.terminate()
        except OSError:
            pass
        try:
            process.wait(timeout=_CANCEL_GRACE_SECONDS)
            return
        except subprocess.TimeoutExpired:
            pass
        try:
            process.kill()
        except OSError:
            pass
        try:
            process.wait(timeout=2.0)
        except Exception:
            pass

    def _cleanup_files(self) -> None:
        for path in (
            self.payload_path,
            self.result_path,
            self.result_path.with_suffix(self.result_path.suffix + ".tmp"),
        ):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    def wait(self):
        process = self._process
        if process is None:
            self._cleanup_files()
            return _failure(
                CompatibilityStatus.INCOMPATIBLE,
                "Inspection cancelled by user before the worker started",
                command=self.command,
                extra={
                    "worker_mode": self.mode,
                    "cancelled": True,
                    "timed_out": False,
                    "abnormal": False,
                    "timeout_seconds": self.timeout,
                },
            )
        timed_out = False
        try:
            while True:
                if self._cancel_requested:
                    self._terminate_process(process)
                    break
                if process.poll() is not None:
                    break
                if self.timeout > 0 and self._started_at is not None:
                    elapsed = time.monotonic() - self._started_at
                    if elapsed > self.timeout:
                        timed_out = True
                        self._terminate_process(process)
                        break
                time.sleep(_POLL_SECONDS)
            try:
                stdout, stderr = process.communicate(timeout=2.0)
            except subprocess.TimeoutExpired:
                self._terminate_process(process)
                try:
                    stdout, stderr = process.communicate(timeout=2.0)
                except Exception:
                    stdout, stderr = "", ""
            returncode = process.returncode
            self._checkpoint(f"worker_exit_observed:{self.source.name}:rc={returncode}:pid={process.pid}")
            result_record = None
            result_error = None
            if self.result_path.is_file():
                try:
                    result_record = json.loads(self.result_path.read_text(encoding="utf-8"))
                    self._checkpoint(f"worker_result_json_read:{self.source.name}:pid={process.pid}")
                except (OSError, ValueError) as exc:
                    result_error = exc
        finally:
            self._cleanup_files()
            self._checkpoint(f"worker_temp_cleanup_done:{self.source.name}")

        diagnostics: Dict[str, Any] = {
            "command": self.command,
            "worker_mode": self.mode,
            "pid": process.pid,
            "returncode": returncode,
            "stdout": (stdout or "")[-4000:],
            "stderr": (stderr or "")[-4000:],
            "timed_out": timed_out,
            "cancelled": bool(self._cancel_requested),
            "abnormal": False,
            "timeout_seconds": self.timeout,
        }
        if self._cancel_requested and not timed_out:
            return _failure(
                CompatibilityStatus.INCOMPATIBLE,
                "Inspection cancelled by user; worker terminated",
                command=self.command,
                returncode=returncode,
                stdout=stdout or "",
                stderr=stderr or "",
                extra={**diagnostics, "cancelled": True},
            )
        if timed_out:
            return _failure(
                CompatibilityStatus.INCOMPATIBLE,
                f"Inspection worker timed out after {self.timeout:g} s; worker terminated",
                command=self.command,
                returncode=returncode,
                stdout=stdout or "",
                stderr=stderr or "",
                extra={**diagnostics, "timed_out": True},
            )
        if returncode is not None and returncode < 0:
            code = returncode & 0xFFFFFFFF
            diagnostics["abnormal"] = True
            return _failure(
                CompatibilityStatus.INCOMPATIBLE,
                f"Inspection worker terminated abnormally (exit {returncode}, 0x{code:08X}); isolated to this file",
                command=self.command,
                returncode=returncode,
                stdout=stdout or "",
                stderr=stderr or "",
                extra=diagnostics,
            )
        if result_record is None and result_error is None:
            diagnostics["abnormal"] = True
            return _failure(
                CompatibilityStatus.INCOMPATIBLE,
                f"Inspection worker produced no result (exit {returncode}); isolated to this file",
                command=self.command,
                returncode=returncode,
                stdout=stdout or "",
                stderr=stderr or "",
                extra=diagnostics,
            )
        if result_error is not None:
            diagnostics["abnormal"] = True
            return _failure(
                CompatibilityStatus.INCOMPATIBLE,
                f"Inspection worker result was unreadable: {result_error}",
                command=self.command,
                returncode=returncode,
                stdout=stdout or "",
                stderr=stderr or "",
                extra=diagnostics,
            )
        record = result_record
        if returncode not in (0, None):
            diagnostics["abnormal"] = True
            return _failure(
                CompatibilityStatus.INCOMPATIBLE,
                f"Inspection worker exited abnormally with code {returncode}",
                command=self.command,
                returncode=returncode,
                stdout=stdout or "",
                stderr=stderr or "",
                extra=diagnostics,
            )
        evidence = InspectionEvidence(
            **{
                key: value
                for key, value in record.get("evidence", {}).items()
                if key in InspectionEvidence.__dataclass_fields__
            }
        )
        inspection = ClipInspection(
            status=CompatibilityStatus(record.get("status", "INCOMPATIBLE")),
            reasons=record.get("reasons", []),
            evidence=evidence,
            warnings=record.get("warnings", []),
            profile_identity=record.get("profile_identity"),
            target_layout=record.get("target_layout"),
        )
        diagnostics.update(record.get("diagnostics", {}))
        diagnostics["worker_mode"] = self.mode
        diagnostics["returncode"] = returncode
        diagnostics["timed_out"] = False
        diagnostics["cancelled"] = False
        diagnostics["abnormal"] = False
        return inspection, diagnostics


def inspect_in_subprocess(
    source: Path,
    inspect_dir: Path,
    *,
    target: Optional[str] = None,
    source_kind: str = "human",
    root: Optional[Path] = None,
    timeout: float = DEFAULT_INSPECTION_TIMEOUT,
):
    """Return (ClipInspection, diagnostics) using an isolated child process."""
    process = InspectionProcess(
        source,
        inspect_dir,
        target=target,
        source_kind=source_kind,
        root=root,
        timeout=timeout,
    )
    process.start()
    return process.wait()


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 2 and args[0] in (_WORKER_ARG, "child"):
        return run_inspection_child(args[1])
    try:
        print(f"Usage: python -m Generalized.gui {_WORKER_ARG} <payload.json>", file=sys.stderr)
    except Exception:
        pass
    return 2


if __name__ == "__main__":
    raise SystemExit(main())



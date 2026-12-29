"""Job-private child process: run the M3 backend."""

from __future__ import annotations

import contextlib

import io
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    job_file = Path(args[0])
    job = json.loads(job_file.read_text(encoding="utf-8"))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Generalized.m3.engine import convert_job
    stdout = io.StringIO()
    stderr = io.StringIO()
    result = None
    error = ""
    try:
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            result = convert_job(job)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    record = {
        "success": bool(result and result.get("success")),
        "error": error,
        "stdout": stdout.getvalue(),
        "stderr": stderr.getvalue(),
    }
    if isinstance(result, dict):
        record.update({k: v for k, v in result.items() if k != "success"})
    (job_file.parent / "converter_result.json").write_text(
        json.dumps(record, indent=2), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

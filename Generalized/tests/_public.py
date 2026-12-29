"""Shared paths and fixture helpers for the public redistributable test suite."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in __import__("sys").path:
    __import__("sys").path.insert(0, str(REPO))

FIXTURES = REPO / "fixtures" / "synthetic"
MANIFEST = FIXTURES / "synthetic_fixtures.json"
TOOLS = REPO / "Generalized" / "m3" / "tools"
HKXC = TOOLS / "hkxc.exe"
JAR = TOOLS / "hkxpack-cli.jar"


def load_manifest() -> dict:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def fixture(name: str) -> Path:
    return FIXTURES / f"{name}.hkx"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def java_unpack(hkx: Path, xml_out: Path) -> Path:
    """Independently unpack a Fallout 4 HKX with the pinned upstream HKXPack CLI."""
    xml_out.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["JAVA_TOOL_OPTIONS"] = "-Xms64m -Xmx512m"
    proc = subprocess.run(["java", "-jar", str(JAR), "unpack", str(hkx), "-o", str(xml_out)],
                          capture_output=True, text=True, env=env)
    if proc.returncode != 0 or not xml_out.is_file():
        raise RuntimeError(f"HKXPack unpack failed: {proc.stdout} {proc.stderr}")
    return xml_out

"""Resolve SAFF icon, documentation and log locations in source or frozen builds."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from PySide6.QtGui import QIcon


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def package_root() -> Path:
    """Root of the portable distribution (frozen) or the source repository."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def resource_root() -> Path:
    """Return the directory containing bundled datas (``_MEIPASS`` when frozen)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parents[2]


def resource_path(*parts: str) -> Path:
    return resource_root().joinpath(*parts)


def documentation_root() -> Path:
    """Portable builds keep supplementary docs under ``Documentation/``."""
    if is_frozen():
        return package_root() / "Documentation"
    return package_root()


def license_filename() -> str:
    """Name of the active license file at the package root."""
    return "LICENSE"


def doc_path(name: str) -> Path:
    """Resolve a bundled document by logical/relative name.

    Root-level files (README, LICENSE) resolve at the package root.
    Supplementary documentation resolves at the repository root in source mode
    and under ``Documentation/`` in the portable distribution.
    """
    if name == "LICENSE":
        return package_root() / "LICENSE"
    candidates = (
        package_root() / name,
        documentation_root() / name,
        resource_root() / name,
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[1]


def default_logs_dir() -> Path:
    """Return the application Logs directory, creating it automatically.

    Normally ``<portable root>/Logs`` (next to ``SAFF.exe``) or
    ``<repository>/Logs`` in source mode.  If the primary location cannot be
    created (for example a read-only installation folder), fall back to a
    per-user temporary location so logging never crashes the application.
    """
    primary = package_root() / "Logs"
    try:
        primary.mkdir(parents=True, exist_ok=True)
        if os.access(primary, os.W_OK):
            return primary
    except OSError:
        pass
    fallback = Path(tempfile.gettempdir()) / "SAFF" / "Logs"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def app_icon() -> QIcon:
    """Load the owner-supplied recoloured saffron icon as a multi-size QIcon."""
    ico = resource_path("saff-icon.ico")
    if ico.is_file():
        return QIcon(str(ico))
    png = resource_path("saff-icon.png")
    if png.is_file():
        return QIcon(str(png))
    return QIcon()

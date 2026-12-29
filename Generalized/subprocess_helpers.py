"""Shared Windows subprocess creation options.

Background conversion tools must not flash console windows when the GUI is
packaged.  stdout/stderr are still captured programmatically by callers.
"""
from __future__ import annotations

import os
import subprocess
from typing import Dict, Any


def hidden_console_kwargs() -> Dict[str, Any]:
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if flags:
            return {"creationflags": flags}
    return {}

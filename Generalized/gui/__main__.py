"""Launch the desktop GUI with ``python -m Generalized.gui``."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _configure_frozen_qt_platform() -> None:
    """Pin the bundled qwindows.dll directory for frozen executables."""
    if not getattr(sys, "frozen", False):
        return
    plugin_dir = Path(getattr(sys, "_MEIPASS", "")) / "PySide6" / "plugins" / "platforms"
    if (plugin_dir / "qwindows.dll").is_file():
        os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(plugin_dir)
        os.environ["QT_QPA_PLATFORM"] = "windows"


def main(argv=None) -> int:
    _configure_frozen_qt_platform()
    args = list(sys.argv[1:] if argv is None else argv)
    if "--inspection-worker" in args:
        from .inspection_worker import main as worker_main

        return worker_main(args)
    if "--conversion-worker" in args:
        from .._converter_worker import main as conversion_main

        return conversion_main(args[args.index("--conversion-worker") + 1 :])
    if args and args[0] == "--selftest":
        from .selftest import main as selftest_main

        return selftest_main(args[1:])
    try:
        from .app import launch
    except ImportError as exc:
        message = (
            "The desktop GUI needs PySide6, which is not installed for this Python.\n"
            "Install it with:  python -m pip install PySide6\n"
            "The conversion backend and CLI work without PySide6."
        )
        print(message, file=sys.stderr)
        print(f"Import error: {exc}", file=sys.stderr)
        return 2
    return launch(argv)


if __name__ == "__main__":
    raise SystemExit(main())

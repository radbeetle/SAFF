"""Hidden diagnostic self-test for the desktop GUI.

Invoked only by an explicit private command-line flag.  It never runs in
normal user operation.  Used to qualify both source mode and the packaged EXE:
real MainWindow, real QThread BatchWorker, real isolated inspection workers.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

def _pid_alive(pid: Optional[int]) -> bool:
    if not pid:
        return False
    if os.name != "nt":
        try:
            os.kill(int(pid), 0)
            return True
        except OSError:
            return False
    import ctypes

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        return bool(ok and code.value == STILL_ACTIVE)
    finally:
        kernel32.CloseHandle(handle)


def _working_set_mb() -> Optional[float]:
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(counters)
        kernel32 = ctypes.windll.kernel32
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        handle = kernel32.GetCurrentProcess()
        psapi = ctypes.windll.psapi
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wintypes.DWORD]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return round(counters.WorkingSetSize / (1024 * 1024), 1)
    except Exception:
        pass
    return None


def _wait(app, predicate: Callable[[], bool], timeout: float = 60.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.05)
    app.processEvents()
    return predicate()


def _visible_windows(app) -> List[Dict[str, Any]]:
    result = []
    for widget in app.topLevelWidgets():
        if widget.isVisible():
            result.append({"class": type(widget).__name__, "title": widget.windowTitle()})
    return result


def _visible_console_windows() -> List[Dict[str, Any]]:
    if os.name != "nt":
        return []
    import ctypes

    user32 = ctypes.windll.user32
    found: List[Dict[str, Any]] = []
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        class_name = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, class_name, 256)
        if class_name.value in ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS", "PseudoConsoleWindow"):
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            title = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, title, 256)
            found.append({"pid": int(pid.value), "class": class_name.value, "title": title.value})
        return True

    callback_ref = callback_type(callback)
    user32.EnumWindows(callback_ref, 0)
    return found


class _ConsoleWatcher:
    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self.max_count = 0
        self.samples: List[Dict[str, Any]] = []

    def start(self) -> None:
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            windows = _visible_console_windows()
            if len(windows) > self.max_count:
                self.max_count = len(windows)
                self.samples.append({"count": len(windows), "windows": windows[:5]})
            time.sleep(0.02)

    def stop(self) -> Dict[str, Any]:
        self._stop.set()
        self._thread.join(timeout=1.0)
        return {"max_count": self.max_count, "samples": self.samples}


def _run(app, window, rows, timeout: float = 120.0) -> Dict[str, Any]:
    start = time.monotonic()
    ok = False
    max_visible = 0
    titles = set()
    deadline = start + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        visible = _visible_windows(app)
        max_visible = max(max_visible, len(visible))
        titles.update(item.get("title", "") for item in visible)
        if window._thread is None and not window.controller.running:
            ok = True
            break
        time.sleep(0.05)
    app.processEvents()
    return {
        "finished": ok,
        "elapsed": round(time.monotonic() - start, 2),
        "max_visible_windows": max_visible,
        "visible_window_titles": sorted(titles),
        "rows": [
            {
                "file": r.filename,
                "source": str(r.source),
                "inspection": str(r.inspection),
                "result": str(r.result),
                "tracks": r.track_count,
                "warnings": list(r.warnings),
                "notes": list(r.notes),
                "motion_class": r.motion_class,
                "layout_profile": r.layout_profile,
                "source_format": r.source_format,
                "source_format_label": r.source_format_label,
                "source_pointer_size": r.source_pointer_size,
                "source_endianness": r.source_endianness,
                "failure_category": r.failure_category,
                "specialized_rejection_reason": r.specialized_rejection_reason,
                "worker_mode": r.diagnostics.get("worker_mode"),
                "returncode": r.diagnostics.get("returncode"),
                "pid": r.diagnostics.get("pid"),
                "timed_out": bool(r.diagnostics.get("timed_out")),
                "cancelled": bool(r.diagnostics.get("cancelled")),
                "abnormal": bool(r.diagnostics.get("abnormal")),
                "pose97_reason": r.pose97_reason,
                "output_path": r.output_path,
                "output_tracks": r.output_track_count,
                "output_sha256": r.output_sha256,
            }
            for r in rows
        ],
    }


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _build_identity() -> Optional[Dict[str, Any]]:
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "build_identity.json")
    candidates.append(Path(__file__).resolve().parents[2] / "release_candidate" / "dist" / "SAFF" / "_internal" / "build_identity.json")
    for candidate in candidates:
        try:
            if candidate.is_file():
                data = json.loads(candidate.read_text(encoding="utf-8"))
                data["path"] = str(candidate)
                return data
        except Exception:
            pass
    return None


def _execution_metadata() -> Dict[str, Any]:
    exe = Path(sys.executable).resolve()
    frozen = bool(getattr(sys, "frozen", False))
    record: Dict[str, Any] = {
        "executed_at_utc": datetime.now(timezone.utc).isoformat(),
        "frozen": frozen,
        "executable": str(exe),
        "executable_sha256": _sha256_file(exe) if frozen and exe.is_file() else None,
        "build_identity": _build_identity(),
    }
    return record


def _window_icon_info(window) -> Dict[str, Any]:
    icon = window.windowIcon()
    sizes = []
    try:
        sizes = [[size.width(), size.height()] for size in icon.availableSizes()]
    except Exception:
        pass
    return {"is_null": bool(icon.isNull()), "available_sizes": sizes}


def _capture_screenshot(app, widget, report: Dict[str, Any], label: str, artifact_dir: Path) -> None:
    try:
        artifact_dir.mkdir(parents=True, exist_ok=True)
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in label)
        target = artifact_dir / f"{report.get('scenario', 'test')}_{safe}.png"
        pixmap = widget.grab()
        if pixmap.save(str(target)):
            report.setdefault("screenshots", []).append(str(target))
    except Exception as exc:
        report.setdefault("screenshot_errors", []).append(f"{label}: {type(exc).__name__}: {exc}")


def _startup_record(window) -> Dict[str, Any]:
    java = None
    try:
        resolved = window.controller.resolved_java()
        java = str(resolved) if resolved else None
    except Exception:
        java = None
    from PySide6.QtWidgets import QApplication
    from .branding import WINDOW_CREDIT
    from .about_dialog import AboutDialog
    about = AboutDialog(window)
    about_info = about.qualification_info()
    about.close_button.click()
    native_title = None
    if os.name == "nt":
        try:
            import ctypes
            user32 = ctypes.windll.user32
            buffer = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(int(window.winId()), buffer, 512)
            native_title = buffer.value
        except Exception:
            native_title = None
    return {
        "window_title": window.windowTitle(),
        "native_window_title": native_title,
        "application_name": QApplication.applicationName(),
        "application_display_name": QApplication.applicationDisplayName(),
        "window_icon": _window_icon_info(window),
        "window_visible": bool(window.isVisible()),
        "credit_text": window.credit_label.text(),
        "credit_matches_brand": window.credit_label.text() == WINDOW_CREDIT,
        "about_button_present": hasattr(window, "about_btn"),
        "about_menu_present": hasattr(window, "about_action"),
        "about_dialog": about_info,
        "log_path": str(window.log_path),
        "diagnostics_path": str(window.diagnostics_path),
        "resolved_java": java,
        "status_text": window.status_label.text(),
        "initial_convert_enabled": bool(window.convert_btn.isEnabled()),
        "initial_table_columns": window.table.columnCount(),
    }


def _auto_dismiss_message_box(action: Dict[str, Any]) -> None:
    from PySide6.QtWidgets import QApplication, QMessageBox
    QApplication.processEvents()
    box = QApplication.activeModalWidget()
    if isinstance(box, QMessageBox):
        action["title"] = box.windowTitle()
        action["text"] = box.text()
        action["icon"] = int(box.icon().value) if hasattr(box.icon(), "value") else str(box.icon())
        if action.get("click_button") is not None:
            button = box.button(action["click_button"])
            if button is not None:
                button.click()
                return
        box.accept()
    else:
        from PySide6.QtCore import QTimer
        QTimer.singleShot(50, lambda: _auto_dismiss_message_box(action))


def _auto_pick_file_dialog(mode: str, paths: List[str], directory: str = "", attempt: int = 0) -> None:
    from PySide6.QtCore import QTimer, QUrl
    from PySide6.QtWidgets import QApplication, QFileDialog
    QApplication.processEvents()
    if attempt > 60:
        return
    dialog = QApplication.activeModalWidget()
    if isinstance(dialog, QFileDialog):
        if mode == "existing_files":
            dialog.setDirectory(str(Path(paths[0]).parent))
            dialog.selectFile(str(Path(paths[0]).name))
        elif mode == "directory":
            dialog.setDirectoryUrl(QUrl.fromLocalFile(directory))
            dialog.setDirectory(directory)
            dialog.selectFile(directory)
        else:
            dialog.setDirectory(str(Path(paths[0]).parent))
            dialog.selectFile(str(Path(paths[0]).name))
        dialog.accept()
        QApplication.processEvents()
        if not dialog.selectedFiles() and attempt < 40:
            QTimer.singleShot(50, lambda: _auto_pick_file_dialog(mode, paths, directory, attempt + 1))
    else:
        QTimer.singleShot(50, lambda: _auto_pick_file_dialog(mode, paths, directory, attempt + 1))


def _configure_frozen_qt_platform() -> None:
    """Ensure frozen PySide6 finds its bundled Windows platform plugin.

    Under rapid process launches on Windows, PyInstaller's temporary extraction
    / DLL search can transiently fail to discover qwindows.dll.  Pinning the
    bundled plugin directory explicitly to this process is safe, local to the
    packaged executable, and avoids a Qt startup abort.
    """
    if not getattr(sys, "frozen", False):
        return
    plugin_dir = Path(sys._MEIPASS) / "PySide6" / "plugins" / "platforms"
    if (plugin_dir / "qwindows.dll").is_file():
        os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(plugin_dir)
        # The minimized package ships only qwindows.dll; never inherit an
        # offscreen/minimal platform selection from a parent test process.
        os.environ["QT_QPA_PLATFORM"] = "windows"


def run_selftest(args: List[str]) -> int:
    _configure_frozen_qt_platform()
    if not args:
        return 2
    report_path = Path(args[0])
    scenario = args[1] if len(args) > 1 else "batch"
    from PySide6.QtWidgets import QApplication, QHeaderView
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from .app import MainWindow, configure_application

    if scenario == "java_missing":
        # Simulate a machine with no usable Java for this process only.  An
        # explicitly configured but missing GENERALIZED_JAVA path makes
        # resolve_java() fail deterministically regardless of host PATH.
        os.environ["GENERALIZED_JAVA"] = str(
            Path(tempfile.gettempdir()) / "SAFF-M81-no-such-java" / "java.exe"
        )

    if scenario in ("gui_interactive", "esp_gui", "java_missing"):
        # The packaged GUI is exercised through real button clicks and modal
        # dialogs.  Force Qt's own file dialog only in this selftest process so
        # the dialog can be driven deterministically without the Windows shell.
        QApplication.setAttribute(Qt.AA_DontUseNativeDialogs, True)
    app = QApplication.instance() or QApplication(["SkyrimToFO4Converter-selftest"])
    report: Dict[str, Any] = {"scenario": scenario, "frozen": bool(getattr(sys, "frozen", False)), "executable": sys.executable}
    report.update(_execution_metadata())
    if scenario == "worker":
        # Direct worker mode check: no QApplication or MainWindow is created.
        report["qapplication_created"] = QApplication.instance() is not None
        report["annotation"] = "direct --inspection-worker process; MainWindow not created"
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        return 0

    configure_application(app)

    work_base = os.environ.get("SAFF_SELFTEST_WORK_BASE", "").strip()
    if work_base:
        Path(work_base).mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="saff-selftest-", dir=work_base or None))
    artifact_dir = Path(os.environ.get("SAFF_SELFTEST_ARTIFACT_DIR", "").strip() or str(report_path.parent))
    artifact_dir.mkdir(parents=True, exist_ok=True)
    report["artifact_dir"] = str(artifact_dir)
    if scenario == "logs_default":
        window = MainWindow()
    else:
        window = MainWindow(log_path=work / "session.log")
    window.show()
    app.processEvents()
    report["startup"] = _startup_record(window)
    report["initial_visible_windows"] = _visible_windows(app)
    _capture_screenshot(app, window, report, "startup", artifact_dir)
    split_before_ml = window.main_log_splitter.sizes()
    main_handle = window.main_log_splitter.handle(1)
    main_pos = QPoint(main_handle.width() // 2, main_handle.height() // 2)
    QTest.mousePress(main_handle, Qt.LeftButton, Qt.NoModifier, main_pos)
    QTest.mouseMove(main_handle, main_pos + QPoint(0, -70))
    QTest.mouseRelease(main_handle, Qt.LeftButton, Qt.NoModifier, main_pos + QPoint(0, -70))
    app.processEvents()
    split_after_ml = window.main_log_splitter.sizes()

    split_before_td = window.table_details_splitter.sizes()
    td_handle = window.table_details_splitter.handle(1)
    td_pos = QPoint(td_handle.width() // 2, td_handle.height() // 2)
    QTest.mousePress(td_handle, Qt.LeftButton, Qt.NoModifier, td_pos)
    QTest.mouseMove(td_handle, td_pos + QPoint(0, -60))
    QTest.mouseRelease(td_handle, Qt.LeftButton, Qt.NoModifier, td_pos + QPoint(0, -60))
    app.processEvents()
    split_after_td = window.table_details_splitter.sizes()

    header = window.table.horizontalHeader()
    widths_before = [header.sectionSize(i) for i in range(window.table.columnCount())]
    x_result = header.sectionPosition(5) + header.sectionSize(5) - 1
    y_header = header.height() // 2
    QTest.mousePress(header.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(x_result, y_header))
    QTest.mouseMove(header.viewport(), QPoint(x_result + 50, y_header))
    QTest.mouseRelease(header.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(x_result + 50, y_header))
    app.processEvents()
    widths_after_result = [header.sectionSize(i) for i in range(window.table.columnCount())]
    x_file = header.sectionPosition(1) + header.sectionSize(1) - 1
    QTest.mousePress(header.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(x_file, y_header))
    QTest.mouseMove(header.viewport(), QPoint(x_file + 80, y_header))
    QTest.mouseRelease(header.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(x_file + 80, y_header))
    app.processEvents()
    widths_after_file = [header.sectionSize(i) for i in range(window.table.columnCount())]
    report["splitters"] = {
        "table_details_class": type(window.table_details_splitter).__name__,
        "main_log_class": type(window.main_log_splitter).__name__,
        "table_details_before": split_before_td,
        "table_details_after": split_after_td,
        "main_log_before": split_before_ml,
        "main_log_after": split_after_ml,
        "table_details_handle_height": td_handle.height(),
        "main_log_handle_height": main_handle.height(),
        "table_details_children_collapsible": window.table_details_splitter.childrenCollapsible(),
        "main_log_children_collapsible": window.main_log_splitter.childrenCollapsible(),
        "header_interactive": header.sectionResizeMode(0) == QHeaderView.Interactive,
        "column_widths_before": widths_before,
        "column_widths_after_result_drag": widths_after_result,
        "column_widths_after_file_drag": widths_after_file,
        "result_column_changed": widths_after_result[5] > widths_before[5],
        "file_column_changed": widths_after_file[1] > widths_after_result[1],
        "horizontal_scroll_max": window.table.horizontalScrollBar().maximum(),
    }
    report["console_windows_baseline"] = len(_visible_console_windows())
    console_watcher = _ConsoleWatcher()
    console_watcher.start()

    try:
        if scenario == "batch":
            ilv_env = os.environ.get("SAFF_SELFTEST_ILV_DIR", "").strip()
            hedy_env = os.environ.get("SAFF_SELFTEST_HEDY_DIR", "").strip()
            if not ilv_env or not hedy_env:
                report["error"] = "SAFF_SELFTEST_ILV_DIR and SAFF_SELFTEST_HEDY_DIR must be set for batch self-test"
                report_path.parent.mkdir(parents=True, exist_ok=True)
                report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
                window.close()
                return 2
            ilv_root = Path(ilv_env)
            hedy_root = Path(hedy_env)
            ilv_files = [ilv_root / f"1ilv{i:02d}.hkx" for i in range(1, 11)]
            window.controller.clear()
            window._refresh_table()
            window._add_paths([str(p) for p in ilv_files])
            report["during_ilv_visible_windows"] = _visible_windows(app)
            report["ilv_batch"] = _run(app, window, window.controller.rows, timeout=120.0)
            report["ilv_worker_modes"] = sorted({r.diagnostics.get("worker_mode") for r in window.controller.rows})
            report["ilv_worker_pids"] = [r.diagnostics.get("pid") for r in window.controller.rows if r.diagnostics.get("pid")]
            report["ilv_pids_alive_after"] = [pid for pid in report["ilv_worker_pids"] if _pid_alive(pid)]
            report["ilv_visible_windows_after"] = _visible_windows(app)

            out = work / "out"
            out.mkdir()
            window._output_dir = str(out)
            window.output_edit.setText(str(out))
            window.controller.set_output_root(out)
            window._update_convert_enabled()
            if not window.controller.eligible_rows():
                report["conversion_skipped"] = "no eligible rows after ilvPoser inspection"
                report["conversion_batch"] = {"finished": False, "elapsed": 0.0, "rows": []}
            else:
                window._start_conversion()
            report["during_conversion_visible_windows"] = _visible_windows(app)
            report["conversion_batch"] = _run(app, window, window.controller.rows, timeout=240.0)
            report["conversion_outputs"] = [
                r["output_path"]
                for r in report["conversion_batch"]["rows"]
                if r.get("output_path")
            ]
            report["output_folder_entries"] = sorted(p.name for p in out.iterdir())
            report["output_folder_directories"] = sorted(p.name for p in out.iterdir() if p.is_dir())
            report["output_folder_clean"] = (
                len(report["output_folder_directories"]) == 0
                and sorted(p.name for p in out.iterdir()) == sorted(p.name for p in ilv_files)
            )
            session_dir = Path(window.controller.adapter.session_dir)
            work_root = session_dir / "work"
            manifest_root = session_dir / "manifests"
            report["session_dir"] = str(session_dir)
            report["work_dir_entries_after_conversion"] = sorted(p.name for p in work_root.iterdir()) if work_root.is_dir() else []
            report["manifest_files"] = sorted(p.name for p in manifest_root.glob("*.json")) if manifest_root.is_dir() else []
            report["batch_summary_exists"] = (session_dir / "reports" / "batch-summary.json").is_file()
            report["visible_windows_after_conversion"] = _visible_windows(app)

            # Make ESP handoff: pre-populated with just-converted files and a
            # default Meshes staging directory for files outside Data\Meshes.
            from .esp_dialog import MakeEspDialog
            from ..esp_tools import build_esp
            converted_paths = [p for p in report["conversion_outputs"] if p]
            dialog = MakeEspDialog(
                window,
                initial_hkx=converted_paths,
                initial_meshes_dir=str(out / "Meshes"),
                log=window._append_log,
            )
            dialog.esp_edit.setText(str(work / "selftest.esp"))
            app.processEvents()
            esp_plan = dialog._plan()
            esp_result = build_esp(esp_plan)
            report["make_esp"] = {
                "hkx_count": dialog.hkx_list.count(),
                "preview": dialog.preview.toPlainText(),
                "meshes_dir": dialog.meshes_edit.text(),
                "stage_checked": dialog.stage_check.isChecked(),
                "success": esp_result.success,
                "created": len(esp_result.created),
                "staged": list(esp_result.staged),
                "esp_path": esp_result.esp_path,
                "errors": list(esp_result.errors),
            }
            dialog.close()

            # Bad HKX isolation: bad row fails, next good row still inspects.
            bad_dir = work / "bad"
            bad_dir.mkdir()
            bad = bad_dir / "not-an-animation.hkx"
            bad.write_bytes(b"this is not a valid hkx animation")
            good = ilv_files[0]
            window.controller.clear()
            window._refresh_table()
            window._add_paths([str(bad), str(good)])
            report["bad_hkx_batch"] = _run(app, window, window.controller.rows, timeout=60.0)
            report["bad_hkx_visible_windows"] = _visible_windows(app)

            # Hedy batch: must complete without relaunching the GUI.
            hedy_files = sorted(hedy_root.glob("*.hkx"))[:10]
            window.controller.clear()
            window._refresh_table()
            window._add_paths([str(p) for p in hedy_files])
            report["during_hedy_visible_windows"] = _visible_windows(app)
            report["hedy_batch"] = _run(app, window, window.controller.rows, timeout=120.0)
            report["hedy_worker_modes"] = sorted({r.diagnostics.get("worker_mode") for r in window.controller.rows})
            report["hedy_worker_pids"] = [r.diagnostics.get("pid") for r in window.controller.rows if r.diagnostics.get("pid")]
            report["hedy_pids_alive_after"] = [pid for pid in report["hedy_worker_pids"] if _pid_alive(pid)]
            report["hedy_visible_windows_after"] = _visible_windows(app)
            report["final_visible_windows"] = _visible_windows(app)

        elif scenario == "mixed":
            config_path = os.environ.get("SAFF_SELFTEST_MIXED_JSON", "").strip()
            if not config_path or not Path(config_path).is_file():
                report["error"] = "SAFF_SELFTEST_MIXED_JSON must point to a mixed-batch fixture JSON"
                report_path.parent.mkdir(parents=True, exist_ok=True)
                report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
                window.close()
                return 2
            config = json.loads(Path(config_path).read_text(encoding="utf-8-sig"))
            out = work / "Data" / "Meshes" / "Actors" / "Character" / "Animations" / "SAFFM6Test"
            out.mkdir(parents=True, exist_ok=True)
            bad_dir = work / "bad"
            bad_dir.mkdir(parents=True, exist_ok=True)
            bad = bad_dir / "not-an-animation.hkx"
            bad.write_bytes(b"this is not a valid hkx animation")
            source_paths = [Path(item) for key in ("moving", "static", "held", "unsupported") for item in config.get(key, [])]
            source_paths.append(bad)
            window.controller.clear()
            window._refresh_table()
            window._add_paths([str(p) for p in source_paths])
            report["during_mixed_visible_windows"] = _visible_windows(app)
            report["mixed_batch"] = _run(app, window, window.controller.rows, timeout=300.0)
            report["mixed_worker_modes"] = sorted({r.diagnostics.get("worker_mode") for r in window.controller.rows})
            report["mixed_worker_pids"] = [r.diagnostics.get("pid") for r in window.controller.rows if r.diagnostics.get("pid")]
            report["mixed_pids_alive_after"] = [pid for pid in report["mixed_worker_pids"] if _pid_alive(pid)]
            report["mixed_visible_windows_after"] = _visible_windows(app)

            window._output_dir = str(out)
            window.output_edit.setText(str(out))
            window.controller.set_output_root(out)
            window._update_convert_enabled()
            if window.controller.eligible_rows():
                window._start_conversion()
            report["during_conversion_visible_windows"] = _visible_windows(app)
            report["conversion_batch"] = _run(app, window, window.controller.rows, timeout=900.0)
            report["conversion_outputs"] = [
                r["output_path"] for r in report["conversion_batch"]["rows"] if r.get("output_path")
            ]
            report["output_folder_entries"] = sorted(p.name for p in out.iterdir())
            report["output_folder_directories"] = sorted(p.name for p in out.iterdir() if p.is_dir())
            report["output_folder_clean"] = (
                len(report["output_folder_directories"]) == 0
                and sorted(p.name for p in out.iterdir()) == sorted(Path(p).name for p in report["conversion_outputs"])
            )
            session_dir = Path(window.controller.adapter.session_dir)
            work_root = session_dir / "work"
            manifest_root = session_dir / "manifests"
            report["session_dir"] = str(session_dir)
            report["work_dir_entries_after_conversion"] = sorted(p.name for p in work_root.iterdir()) if work_root.is_dir() else []
            report["manifest_files"] = sorted(p.name for p in manifest_root.glob("*.json")) if manifest_root.is_dir() else []
            report["batch_summary_exists"] = (session_dir / "reports" / "batch-summary.json").is_file()
            report["visible_windows_after_conversion"] = _visible_windows(app)

            from .esp_dialog import MakeEspDialog
            from ..esp_tools import build_esp
            from ..esp_tools import parse_esp
            converted_paths = [p for p in report["conversion_outputs"] if p]
            dialog = MakeEspDialog(
                window,
                initial_hkx=converted_paths,
                initial_meshes_dir="",
                log=window._append_log,
            )
            esp_path = work / "SAFFM6Test.esp"
            dialog.esp_edit.setText(str(esp_path))
            app.processEvents()
            esp_plan = dialog._plan()
            esp_result = build_esp(esp_plan)
            report["make_esp"] = {
                "hkx_count": dialog.hkx_list.count(),
                "preview": dialog.preview.toPlainText(),
                "success": esp_result.success,
                "created": len(esp_result.created),
                "created_records": esp_result.created,
                "staged": list(esp_result.staged),
                "esp_path": esp_result.esp_path,
                "errors": list(esp_result.errors),
            }
            if esp_path.is_file():
                parsed_esp = parse_esp(esp_path)
                report["make_esp"]["parsed"] = {
                    "idle_count": len(parsed_esp["idle_records"]),
                    "editor_ids": sorted(parsed_esp["edids"]),
                    "gnams": sorted(parsed_esp["gnams"]),
                    "max_form_id": parsed_esp["max_form_id"],
                    "header_flags": parsed_esp["header_flags"],
                }
            dialog.close()
            report["final_visible_windows"] = _visible_windows(app)

        elif scenario in ("le_batch", "le_mixed"):
            config_env = "SAFF_SELFTEST_LE_JSON" if scenario == "le_batch" else "SAFF_SELFTEST_MIXED_JSON"
            config_path = os.environ.get(config_env, "").strip()
            if not config_path or not Path(config_path).is_file():
                report["error"] = f"{config_env} must point to a fixture JSON"
                report_path.parent.mkdir(parents=True, exist_ok=True)
                report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
                window.close()
                return 2
            config = json.loads(Path(config_path).read_text(encoding="utf-8-sig"))
            out = work / "Data" / "Meshes" / "Actors" / "Character" / "Animations" / ("SAFFLEBatch" if scenario == "le_batch" else "SAFFLEMixed")
            out.mkdir(parents=True, exist_ok=True)
            bad_dir = work / "bad"
            bad_dir.mkdir(parents=True, exist_ok=True)
            bad = bad_dir / "not-an-animation.hkx"
            bad.write_bytes(b"this is not a valid hkx animation")
            source_paths = [
                Path(item)
                for key in ("moving", "static", "held", "unsupported")
                for item in config.get(key, [])
            ]
            source_paths.append(bad)
            window.controller.clear()
            window._refresh_table()
            window._add_paths([str(p) for p in source_paths])
            report["source_paths"] = [str(p) for p in source_paths]
            report["during_mixed_visible_windows"] = _visible_windows(app)
            report["mixed_batch"] = _run(app, window, window.controller.rows, timeout=300.0)
            report["mixed_worker_modes"] = sorted({r.diagnostics.get("worker_mode") for r in window.controller.rows})
            report["mixed_worker_pids"] = [r.diagnostics.get("pid") for r in window.controller.rows if r.diagnostics.get("pid")]
            report["mixed_pids_alive_after"] = [pid for pid in report["mixed_worker_pids"] if _pid_alive(pid)]
            report["mixed_visible_windows_after"] = _visible_windows(app)

            window._output_dir = str(out)
            window.output_edit.setText(str(out))
            window.controller.set_output_root(out)
            window._update_convert_enabled()
            if window.controller.eligible_rows():
                window._start_conversion()
            report["during_conversion_visible_windows"] = _visible_windows(app)
            report["conversion_batch"] = _run(app, window, window.controller.rows, timeout=900.0)
            report["conversion_outputs"] = [
                r["output_path"] for r in report["conversion_batch"]["rows"] if r.get("output_path")
            ]
            report["output_folder_entries"] = sorted(p.name for p in out.iterdir())
            report["output_folder_directories"] = sorted(p.name for p in out.iterdir() if p.is_dir())
            report["output_folder_clean"] = (
                len(report["output_folder_directories"]) == 0
                and sorted(p.name for p in out.iterdir()) == sorted(Path(p).name for p in report["conversion_outputs"])
            )
            session_dir = Path(window.controller.adapter.session_dir)
            work_root = session_dir / "work"
            manifest_root = session_dir / "manifests"
            report["session_dir"] = str(session_dir)
            report["work_dir_entries_after_conversion"] = sorted(p.name for p in work_root.iterdir()) if work_root.is_dir() else []
            manifest_files = sorted(manifest_root.glob("*.json")) if manifest_root.is_dir() else []
            report["manifest_files"] = [p.name for p in manifest_files]
            report["manifest_records"] = []
            for manifest_file in manifest_files:
                try:
                    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
                    report["manifest_records"].append({
                        "manifest": manifest_file.name,
                        "source": (manifest.get("source") or {}).get("original_filename"),
                        "source_sha256": (manifest.get("source") or {}).get("sha256"),
                        "success": manifest.get("success"),
                        "status": manifest.get("status"),
                        "source_format": (manifest.get("provenance") or {}).get("source_format", {}).get("format"),
                        "pointer_size": (manifest.get("provenance") or {}).get("source_format", {}).get("pointer_size"),
                        "source_timing_format": (manifest.get("source_timing") or {}).get("source_format"),
                        "warnings": manifest.get("warnings", []),
                        "omitted_severity": ((manifest.get("provenance") or {}).get("retarget") or {}).get("omitted_activity_severity"),
                        "output_timing": manifest.get("output_timing"),
                        "output_sha256": manifest.get("output_sha256"),
                    })
                except Exception as exc:
                    report["manifest_records"].append({"manifest": manifest_file.name, "error": repr(exc)})
            report["batch_summary_exists"] = (session_dir / "reports" / "batch-summary.json").is_file()
            report["visible_windows_after_conversion"] = _visible_windows(app)

            from .esp_dialog import MakeEspDialog
            from ..esp_tools import build_esp
            from ..esp_tools import parse_esp
            converted_paths = [p for p in report["conversion_outputs"] if p]
            dialog = MakeEspDialog(
                window,
                initial_hkx=converted_paths,
                initial_meshes_dir="",
                log=window._append_log,
            )
            esp_path = work / ("SAFFLEBatch.esp" if scenario == "le_batch" else "SAFFLEMixed.esp")
            dialog.esp_edit.setText(str(esp_path))
            app.processEvents()
            esp_plan = dialog._plan()
            esp_result = build_esp(esp_plan)
            report["make_esp"] = {
                "hkx_count": dialog.hkx_list.count(),
                "success": esp_result.success,
                "created": len(esp_result.created),
                "staged": list(esp_result.staged),
                "esp_path": esp_result.esp_path,
                "errors": list(esp_result.errors),
            }
            if esp_path.is_file():
                parsed_esp = parse_esp(esp_path)
                report["make_esp"]["parsed"] = {
                    "idle_count": len(parsed_esp["idle_records"]),
                    "gnams": sorted(parsed_esp["gnams"]),
                }
            dialog.close()
            report["final_visible_windows"] = _visible_windows(app)

        elif scenario in ("cancel", "timeout", "close"):
            ilv_env = os.environ.get("SAFF_SELFTEST_ILV_DIR", "").strip()
            if not ilv_env:
                report["error"] = "SAFF_SELFTEST_ILV_DIR must be set for this self-test"
                report_path.parent.mkdir(parents=True, exist_ok=True)
                report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
                window.close()
                return 2
            ilv_root = Path(ilv_env)
            hang_file = ilv_root / "1ilv01.hkx"
            good_file = ilv_root / "1ilv02.hkx"
            os.environ["SAFF_SELFTEST_MODE"] = "1"
            os.environ["GENERALIZED_TEST_HANG_INSPECTION"] = "1ilv01"
            if scenario == "timeout":
                window.controller.adapter.inspection_timeout = 1.0
            window.controller.clear()
            window._refresh_table()
            window._add_paths([str(hang_file), str(good_file)])
            # Wait for the first active worker to appear.
            _wait(app, lambda: window.controller.adapter._active_inspection is not None and window.controller.adapter._active_inspection.pid is not None, timeout=10.0)
            active = window.controller.adapter._active_inspection
            pid = active.pid if active is not None else None
            report["active_worker_pid"] = pid
            report["visible_windows_while_inspecting"] = _visible_windows(app)
            if scenario == "cancel":
                window._cancel_remaining()
                report["after_cancel"] = _run(app, window, window.controller.rows, timeout=15.0)
                report["pid_alive_after"] = _pid_alive(pid)
                report["visible_windows_after"] = _visible_windows(app)
            elif scenario == "timeout":
                report["after_timeout"] = _run(app, window, window.controller.rows, timeout=20.0)
                report["pid_alive_after"] = _pid_alive(pid)
                report["visible_windows_after"] = _visible_windows(app)
            else:  # close
                t0 = time.monotonic()
                window.close()
                app.processEvents()
                report["close_elapsed"] = round(time.monotonic() - t0, 2)
                report["pid_alive_after_close"] = _pid_alive(pid)
                report["window_visible_after_close"] = window.isVisible()
                report["thread_after_close"] = window._thread is not None
                report["visible_windows_after_close"] = _visible_windows(app)

        elif scenario == "stress":
            from .controller import ResultState
            ilv_env = os.environ.get("SAFF_SELFTEST_ILV_DIR", "").strip()
            if not ilv_env:
                report["error"] = "SAFF_SELFTEST_ILV_DIR must be set for stress self-test"
                report_path.parent.mkdir(parents=True, exist_ok=True)
                report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
                window.close()
                return 2
            ilv_root = Path(ilv_env)
            ilv_files = sorted(ilv_root.glob("*.hkx"))
            report["memory_start_mb"] = _working_set_mb()
            window.controller.clear()
            window._refresh_table()
            window._add_paths([str(p) for p in ilv_files])
            report["during_inspection_visible_windows"] = _visible_windows(app)
            report["inspection"] = _run(app, window, window.controller.rows, timeout=1200.0)
            report["memory_after_inspection_mb"] = _working_set_mb()
            rows = list(window.controller.rows)
            report["files_attempted"] = len(rows)
            report["files_completed"] = sum(1 for r in rows if str(r.inspection) not in ("Waiting", "Inspecting..."))
            report["status_counts"] = dict(Counter(str(r.inspection) for r in rows))
            report["worker_returncode_counts"] = dict(Counter(str(r.diagnostics.get("returncode")) for r in rows))
            report["parent_failures"] = [
                {"file": r.filename, "inspection": str(r.inspection), "reason": r.result_reason}
                for r in rows
                if str(r.inspection) == "Inspection failed" or r.diagnostics.get("abnormal")
            ]
            # A just-exited Windows process can briefly remain in the OS PID
            # table; wait up to 2 s for the 298 short-lived workers to reap
            # before recording the alive-PID invariant.
            deadline_reap = time.monotonic() + 2.0
            while time.monotonic() < deadline_reap:
                pids = [r.diagnostics.get("pid") for r in rows if r.diagnostics.get("pid")]
                alive = [pid for pid in pids if _pid_alive(pid)]
                if not alive:
                    break
                app.processEvents()
                time.sleep(0.1)
            report["worker_pid_count"] = len(pids)
            report["unique_worker_pids"] = len(set(pids))
            report["worker_pids_alive_after_inspection"] = alive
            report["visible_windows_after_inspection"] = _visible_windows(app)

            eligible = [r for r in rows if r.eligible]
            subset = eligible[:25]
            window.controller.set_all_included(False)
            for r in subset:
                window.controller.set_included(r, True)
            out = work / "stress_out"
            out.mkdir()
            window._output_dir = str(out)
            window.output_edit.setText(str(out))
            window.controller.set_output_root(out)
            window._update_convert_enabled()
            window._start_conversion()
            report["during_conversion_visible_windows"] = _visible_windows(app)
            report["conversion"] = _run(app, window, subset, timeout=900.0)
            report["memory_after_conversion_mb"] = _working_set_mb()
            report["conversion_attempted"] = len(subset)
            report["conversion_succeeded"] = sum(
                1 for r in subset if r.result in (ResultState.SUCCESS, ResultState.SUCCESS_WITH_WARNINGS)
            )
            report["conversion_tracks"] = sorted({r.output_track_count for r in subset if r.output_track_count is not None})
            report["output_entries"] = sorted(p.name for p in out.iterdir())
            report["output_directories"] = sorted(p.name for p in out.iterdir() if p.is_dir())
            conversion_pids = [r.diagnostics.get("pid") for r in subset if r.diagnostics.get("pid")]
            report["worker_pids_alive_after_conversion"] = [pid for pid in conversion_pids if _pid_alive(pid)]
            report["final_visible_windows"] = _visible_windows(app)

        elif scenario == "collision":
            ilv_env = os.environ.get("SAFF_SELFTEST_ILV_DIR", "").strip()
            if not ilv_env:
                report["error"] = "SAFF_SELFTEST_ILV_DIR must be set for collision self-test"
                report_path.parent.mkdir(parents=True, exist_ok=True)
                report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
                window.close()
                return 2
            ilv_root = Path(ilv_env)
            src = ilv_root / "1ilv01.hkx"
            out = work / "collision_out"
            out.mkdir()
            window.controller.clear()
            window._refresh_table()
            window._add_paths([str(src)])
            report["inspect_first"] = _run(app, window, window.controller.rows, timeout=60.0)
            window._output_dir = str(out)
            window.output_edit.setText(str(out))
            window.controller.set_output_root(out)
            window._update_convert_enabled()
            window._start_conversion()
            report["first_conversion"] = _run(app, window, window.controller.rows, timeout=120.0)
            existing = out / src.name
            first_hash = existing.read_bytes() if existing.is_file() else b""
            report["first_entries"] = sorted(p.name for p in out.iterdir())
            # Second attempt at the same output must skip, not overwrite.
            window.controller.clear()
            window._refresh_table()
            window._add_paths([str(src)])
            _run(app, window, window.controller.rows, timeout=60.0)
            window._update_convert_enabled()
            window._start_conversion()
            report["second_conversion"] = _run(app, window, window.controller.rows, timeout=120.0)
            report["existing_file_unchanged"] = existing.is_file() and existing.read_bytes() == first_hash
            # Two different source folders with the same filename in one batch.
            dup_a = work / "dup_a" / "1ilv02.hkx"
            dup_b = work / "dup_b" / "1ilv02.hkx"
            dup_a.parent.mkdir(parents=True)
            dup_b.parent.mkdir(parents=True)
            shutil.copy2(ilv_root / "1ilv02.hkx", dup_a)
            shutil.copy2(ilv_root / "1ilv02.hkx", dup_b)
            out2 = work / "dup_out"
            out2.mkdir()
            window.controller.clear()
            window._refresh_table()
            window._add_paths([str(dup_a), str(dup_b)])
            _run(app, window, window.controller.rows, timeout=60.0)
            window._output_dir = str(out2)
            window.output_edit.setText(str(out2))
            window.controller.set_output_root(out2)
            window._update_convert_enabled()
            window._start_conversion()
            report["duplicate_name_batch"] = _run(app, window, window.controller.rows, timeout=120.0)
            report["duplicate_name_entries"] = sorted(p.name for p in out2.iterdir())

        elif scenario == "public_packaged":
            # Fully public packaged-application workflow on committed synthetic
            # LE/SE fixtures, including anonymous 97-track conversion and ESP.
            fixture_env = os.environ.get("SAFF_SELFTEST_FIXTURE_DIR", "").strip()
            if not fixture_env or not Path(fixture_env).is_dir():
                report["error"] = "SAFF_SELFTEST_FIXTURE_DIR must point to fixtures/synthetic"
                report_path.parent.mkdir(parents=True, exist_ok=True)
                report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
                window.close()
                return 2
            fixture_root = Path(fixture_env)
            names = ("le_anon97_rich.hkx", "se_anon97_rich.hkx", "le_named99_rich.hkx")
            sources = [fixture_root / name for name in names]
            missing = [str(p) for p in sources if not p.is_file()]
            if missing:
                report["error"] = f"missing public fixtures: {missing}"
                report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
                window.close()
                return 2
            window.controller.clear()
            window._refresh_table()
            window._add_paths([str(p) for p in sources])
            report["inspection"] = _run(app, window, window.controller.rows, timeout=180.0)
            report["eligible_count"] = len(window.controller.eligible_rows())
            out = work / "public_packaged_out"
            out.mkdir()
            window._output_dir = str(out)
            window.output_edit.setText(str(out))
            window.controller.set_output_root(out)
            window._update_convert_enabled()
            window._start_conversion()
            report["during_conversion_visible_windows"] = _visible_windows(app)
            report["conversion"] = _run(app, window, window.controller.rows, timeout=300.0)
            _capture_screenshot(app, window, report, "public_conversion", artifact_dir)
            report["conversion_outputs"] = [
                r["output_path"] for r in report["conversion"]["rows"] if r.get("output_path")
            ]
            report["output_entries"] = sorted(p.name for p in out.iterdir())
            from .esp_dialog import MakeEspDialog
            from ..esp_tools import build_esp, parse_esp
            dialog = MakeEspDialog(
                window,
                initial_hkx=[p for p in report["conversion_outputs"] if p],
                initial_meshes_dir=str(out / "Meshes"),
                log=window._append_log,
            )
            esp_path = work / "SAFFPublicPackaged.esp"
            dialog.esp_edit.setText(str(esp_path))
            app.processEvents()
            esp_result = build_esp(dialog._plan())
            report["make_esp"] = {
                "success": esp_result.success,
                "created": len(esp_result.created),
                "esp_path": esp_result.esp_path,
                "errors": list(esp_result.errors),
            }
            if esp_path.is_file():
                parsed = parse_esp(esp_path)
                report["make_esp"]["parsed"] = {
                    "idle_count": len(parsed["idle_records"]),
                    "gnams": sorted(parsed["gnams"]),
                }
            dialog.close()
            report["final_visible_windows"] = _visible_windows(app)

        elif scenario == "logs_default":
            # Default logging location (<package root>/Logs) with a working
            # directory different from the executable directory.
            from unittest.mock import patch
            from PySide6.QtCore import QUrl
            fixture_env = os.environ.get("SAFF_SELFTEST_FIXTURE_DIR", "").strip()
            if not fixture_env or not Path(fixture_env).is_dir():
                report["error"] = "SAFF_SELFTEST_FIXTURE_DIR must point to fixtures/synthetic"
                report_path.parent.mkdir(parents=True, exist_ok=True)
                report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
                window.close()
                return 2
            source = Path(fixture_env) / "le_anon97_rich.hkx"
            if not source.is_file():
                report["error"] = f"missing public fixture: {source}"
                report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
                window.close()
                return 2
            logs_dir = window.log_path.parent
            cwd_path = Path.cwd()
            expected_root = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
                             else Path(__file__).resolve().parents[2])
            report["logs"] = {
                "cwd": str(cwd_path),
                "executable_dir": str(Path(sys.executable).resolve().parent),
                "log_path": str(window.log_path),
                "diagnostics_path": str(window.diagnostics_path),
                "logs_dir": str(logs_dir),
                "logs_dir_name": logs_dir.name,
                "logs_dir_exists": logs_dir.is_dir(),
                "logs_dir_is_package_root_logs": logs_dir == expected_root / "Logs",
                "cwd_log_files": sorted(p.name for p in cwd_path.glob("*.log")),
                "cwd_has_logs_dir": (cwd_path / "Logs").exists(),
            }
            window.controller.clear()
            window._refresh_table()
            window._add_paths([str(source)])
            _capture_screenshot(app, window, report, "logs_startup", artifact_dir)
            report["inspection"] = _run(app, window, window.controller.rows, timeout=180.0)
            out = work / "logs_default_out"
            out.mkdir()
            window._output_dir = str(out)
            window.output_edit.setText(str(out))
            window.controller.set_output_root(out)
            window._update_convert_enabled()
            window._start_conversion()
            report["conversion"] = _run(app, window, window.controller.rows, timeout=300.0)
            report["rows"] = [
                {
                    "file": r.filename,
                    "inspection": str(r.inspection),
                    "result": str(r.result),
                    "tracks": r.track_count,
                    "output_tracks": r.output_track_count,
                    "output_path": r.output_path,
                    "worker_mode": r.diagnostics.get("worker_mode"),
                }
                for r in window.controller.rows
            ]
            opened: Dict[str, Any] = {}
            with patch("Generalized.gui.app.QDesktopServices.openUrl",
                       side_effect=lambda url: opened.setdefault("url", url.toString()) or True):
                QTest.mouseClick(window.open_log_btn, Qt.LeftButton)
                app.processEvents()
            log_text = window.log_path.read_text(encoding="utf-8", errors="replace") if window.log_path.is_file() else ""
            diag_text = window.diagnostics_path.read_text(encoding="utf-8", errors="replace") if window.diagnostics_path.is_file() else ""
            expected_url = QUrl.fromLocalFile(str(window.log_path.resolve())).toString()
            report["logs"].update({
                "log_exists": window.log_path.is_file(),
                "log_bytes": window.log_path.stat().st_size if window.log_path.is_file() else 0,
                "log_has_start": "SAFF 1.0.0 started" in log_text,
                "log_has_batch_finished": "Batch finished" in log_text,
                "log_has_worker_line": "worker" in log_text.lower(),
                "log_tail": log_text.splitlines()[-10:],
                "diagnostics_exists": window.diagnostics_path.is_file(),
                "diagnostics_bytes": window.diagnostics_path.stat().st_size if window.diagnostics_path.is_file() else 0,
                "diagnostics_has_worker_start": "batch_worker_start" in diag_text,
                "diagnostics_has_finish_slot": "gui_batch_finished_slot" in diag_text,
                "diagnostics_head": diag_text.splitlines()[:4],
                "open_log_url": opened.get("url"),
                "open_log_expected_url": expected_url,
                "open_log_matches": opened.get("url") == expected_url,
                "logs_dir_entries": sorted(p.name for p in logs_dir.iterdir()) if logs_dir.is_dir() else [],
            })

        elif scenario == "startup":
            # Startup record (title, icon, About dialog, Java status) was captured above.
            from .about_dialog import AboutDialog
            about = AboutDialog(window)
            about.show()
            app.processEvents()
            _capture_screenshot(app, about, report, "about_dialog", artifact_dir)
            about.close_button.click()
            report["idle"] = True

        elif scenario == "idle_close":
            t0 = time.monotonic()
            window.close()
            app.processEvents()
            report["close_elapsed"] = round(time.monotonic() - t0, 3)
            report["window_visible_after_close"] = window.isVisible()
            report["thread_after_close"] = window._thread is not None
            report["visible_windows_after_close"] = _visible_windows(app)

        elif scenario == "abnormal":
            ilv_env = os.environ.get("SAFF_SELFTEST_ILV_DIR", "").strip()
            if not ilv_env:
                report["error"] = "SAFF_SELFTEST_ILV_DIR must be set for abnormal self-test"
                report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
                window.close()
                return 2
            ilv_root = Path(ilv_env)
            os.environ["SAFF_SELFTEST_MODE"] = "1"
            os.environ["GENERALIZED_TEST_ABNORMAL_FOR"] = "1ilv01"
            window.controller.clear()
            window._refresh_table()
            window._add_paths([str(ilv_root / "1ilv01.hkx"), str(ilv_root / "1ilv02.hkx")])
            report["after_abnormal"] = _run(app, window, window.controller.rows, timeout=60.0)
            pids = [r.diagnostics.get("pid") for r in window.controller.rows if r.diagnostics.get("pid")]
            report["worker_pids"] = pids
            report["pids_alive_after"] = [pid for pid in pids if _pid_alive(pid)]
            report["visible_windows_after"] = _visible_windows(app)

        elif scenario == "convert_cancel":
            ilv_env = os.environ.get("SAFF_SELFTEST_ILV_DIR", "").strip()
            if not ilv_env:
                report["error"] = "SAFF_SELFTEST_ILV_DIR must be set for conversion-cancel self-test"
                report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
                window.close()
                return 2
            ilv_root = Path(ilv_env)
            ilv_files = [ilv_root / f"1ilv{i:02d}.hkx" for i in range(1, 11)]
            window.controller.clear()
            window._refresh_table()
            window._add_paths([str(p) for p in ilv_files])
            report["inspection"] = _run(app, window, window.controller.rows, timeout=120.0)
            out = work / "convert_cancel_out"
            out.mkdir()
            window._output_dir = str(out)
            window.output_edit.setText(str(out))
            window.controller.set_output_root(out)
            window._update_convert_enabled()
            report["convert_enabled_before_click"] = window.convert_btn.isEnabled()
            QTest.mouseClick(window.convert_btn, Qt.LeftButton)
            started = _wait(
                app,
                lambda: window.controller.running_mode == "conversion" and any(str(r.result) == "Success" for r in window.controller.rows),
                timeout=60.0,
            )
            report["saw_first_success_before_cancel"] = started
            _capture_screenshot(app, window, report, "during_conversion", artifact_dir)
            QTest.mouseClick(window.cancel_btn, Qt.LeftButton)
            report["after_cancel"] = _run(app, window, window.controller.rows, timeout=120.0)
            report["status_after_cancel"] = window.status_label.text()
            report["thread_after_cancel"] = window._thread is not None
            report["output_entries"] = sorted(p.name for p in out.iterdir())
            report["result_counts"] = dict(Counter(str(r.result) for r in window.controller.rows))
            report["visible_windows_after_cancel"] = _visible_windows(app)

        elif scenario == "convert_close":
            ilv_env = os.environ.get("SAFF_SELFTEST_ILV_DIR", "").strip()
            if not ilv_env:
                report["error"] = "SAFF_SELFTEST_ILV_DIR must be set for conversion-close self-test"
                report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
                window.close()
                return 2
            ilv_root = Path(ilv_env)
            ilv_files = [ilv_root / f"1ilv{i:02d}.hkx" for i in range(1, 11)]
            window.controller.clear()
            window._refresh_table()
            window._add_paths([str(p) for p in ilv_files])
            report["inspection"] = _run(app, window, window.controller.rows, timeout=120.0)
            out = work / "convert_close_out"
            out.mkdir()
            window._output_dir = str(out)
            window.output_edit.setText(str(out))
            window.controller.set_output_root(out)
            window._update_convert_enabled()
            QTest.mouseClick(window.convert_btn, Qt.LeftButton)
            started = _wait(app, lambda: window.controller.running_mode == "conversion", timeout=30.0)
            report["saw_conversion_running"] = started
            _capture_screenshot(app, window, report, "before_close", artifact_dir)
            t0 = time.monotonic()
            window.close()
            app.processEvents()
            report["close_elapsed"] = round(time.monotonic() - t0, 3)
            report["window_visible_after_close"] = window.isVisible()
            report["thread_after_close"] = window._thread is not None
            report["result_counts"] = dict(Counter(str(r.result) for r in window.controller.rows))
            report["output_entries"] = sorted(p.name for p in out.iterdir())
            report["visible_windows_after_close"] = _visible_windows(app)

        elif scenario == "java_missing":
            ilv_env = os.environ.get("SAFF_SELFTEST_ILV_DIR", "").strip()
            if not ilv_env:
                report["error"] = "SAFF_SELFTEST_ILV_DIR must be set for java-missing self-test"
                report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
                window.close()
                return 2
            ilv_root = Path(ilv_env)
            window.controller.clear()
            window._refresh_table()
            window._add_paths([str(ilv_root / "1ilv01.hkx")])
            report["inspection"] = _run(app, window, window.controller.rows, timeout=60.0)
            out = work / "java_missing_out"
            out.mkdir()
            window._output_dir = str(out)
            window.output_edit.setText(str(out))
            window.controller.set_output_root(out)
            window._update_convert_enabled()
            QTest.mouseClick(window.select_all_btn, Qt.LeftButton)
            app.processEvents()
            action: Dict[str, Any] = {}
            from PySide6.QtWidgets import QMessageBox
            action["click_button"] = QMessageBox.Ok
            from PySide6.QtCore import QTimer
            QTimer.singleShot(150, lambda: _auto_dismiss_message_box(action))
            QTest.mouseClick(window.convert_btn, Qt.LeftButton)
            app.processEvents()
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and "title" not in action:
                app.processEvents()
                time.sleep(0.05)
            report["resolved_java"] = report.get("startup", {}).get("resolved_java")
            report["configured_java_override"] = os.environ.get("GENERALIZED_JAVA")
            report["dialog"] = action
            report["output_entries"] = sorted(p.name for p in out.iterdir())
            report["thread_started"] = window._thread is not None

        elif scenario == "gui_interactive":
            from PySide6.QtCore import QMimeData, QPointF, QTimer, QUrl
            from PySide6.QtGui import QDragEnterEvent, QDropEvent
            from PySide6.QtWidgets import QFileDialog, QMessageBox
            from unittest.mock import patch
            ilv_env = os.environ.get("SAFF_SELFTEST_ILV_DIR", "").strip()
            if not ilv_env:
                report["error"] = "SAFF_SELFTEST_ILV_DIR must be set for gui_interactive"
                report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
                window.close()
                return 2
            ilv_root = Path(ilv_env)
            report["native_dialogs_disabled_for_automation"] = True

            # Drive the real buttons and handlers, substituting deterministic
            # QFileDialog static results for the Windows shell picker.  This
            # avoids the nondeterministic modal dialog timer race while still
            # exercising _add_files/_add_folder/_choose_output and the full
            # controller/inspection/conversion chain.
            def click_pick(button, mode, paths, directory=""):
                if mode == "existing_files":
                    with patch.object(QFileDialog, "getOpenFileNames", return_value=(list(paths), "")):
                        QTest.mouseClick(button, Qt.LeftButton)
                        app.processEvents()
                elif mode == "directory":
                    with patch.object(QFileDialog, "getExistingDirectory", return_value=directory):
                        QTest.mouseClick(button, Qt.LeftButton)
                        app.processEvents()
                else:
                    with patch.object(QFileDialog, "getOpenFileName", return_value=(paths[0], "")):
                        QTest.mouseClick(button, Qt.LeftButton)
                        app.processEvents()

            # Add Files through the real button and modal file dialog.
            one = ilv_root / "1ilv01.hkx"
            click_pick(window.add_files_btn, "existing_files", [str(one)])
            report["add_files_rows_after_dialog"] = len(window.controller.rows)
            report["add_files_inspection"] = _run(app, window, window.controller.rows, timeout=60.0)

            # Add Folder through the real button and modal directory dialog.
            folder = work / "Add Folder 输入"
            folder.mkdir()
            shutil.copy2(ilv_root / "1ilv02.hkx", folder / "1ilv02.hkx")
            shutil.copy2(ilv_root / "1ilv03.hkx", folder / "1ilv03.hkx")
            click_pick(window.add_folder_btn, "directory", [], str(folder))
            report["add_folder_rows_after_dialog"] = len(window.controller.rows)
            report["add_folder_inspection"] = _run(app, window, window.controller.rows, timeout=90.0)

            # Select row -> details pane updates.
            rect = window.table.visualItemRect(window.table.item(0, 1))
            QTest.mouseClick(window.table.viewport(), Qt.LeftButton, Qt.NoModifier, rect.center())
            app.processEvents()
            report["selected_rows"] = [r.filename for r in window._selected_rows()]
            report["details_after_selection"] = window.details.toPlainText()
            _capture_screenshot(app, window, report, "rows_details", artifact_dir)

            # Toggle Include checkbox by clicking the table cell.
            check_rect = window.table.visualItemRect(window.table.item(0, 0))
            before = window.controller.rows[0].included
            QTest.mouseClick(window.table.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(check_rect.left() + 10, check_rect.center().y()))
            app.processEvents()
            report["include_toggle"] = {"before": before, "after": window.controller.rows[0].included, "convert_enabled": window.convert_btn.isEnabled()}

            # Select None / Select All buttons.
            QTest.mouseClick(window.select_none_btn, Qt.LeftButton)
            app.processEvents()
            report["included_after_select_none"] = [r.included for r in window.controller.rows]
            QTest.mouseClick(window.select_all_btn, Qt.LeftButton)
            app.processEvents()
            report["included_after_select_all"] = [r.included for r in window.controller.rows]

            # Remove Selected button.
            rect2 = window.table.visualItemRect(window.table.item(1, 1))
            QTest.mouseClick(window.table.viewport(), Qt.LeftButton, Qt.NoModifier, rect2.center())
            app.processEvents()
            before_remove = len(window.controller.rows)
            QTest.mouseClick(window.remove_btn, Qt.LeftButton)
            app.processEvents()
            report["remove_selected"] = {"before": before_remove, "after": len(window.controller.rows)}

            # Clear List button.
            QTest.mouseClick(window.clear_btn, Qt.LeftButton)
            app.processEvents()
            report["rows_after_clear"] = len(window.controller.rows)

            # Drag/drop event path on the real table viewport (synthetic Qt drop).
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(str(ilv_root / "1ilv01.hkx")), QUrl.fromLocalFile(str(ilv_root / "1ilv02.hkx"))])
            drag_enter = QDragEnterEvent(QPoint(20, 20), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
            QApplication.sendEvent(window.table.viewport(), drag_enter)
            drop = QDropEvent(QPointF(20, 20), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
            QApplication.sendEvent(window.table.viewport(), drop)
            app.processEvents()
            report["drop"] = {"drag_accepted": bool(drag_enter.isAccepted()), "drop_accepted": bool(drop.isAccepted()), "rows_after_drop": len(window.controller.rows)}
            report["drop_inspection"] = _run(app, window, window.controller.rows, timeout=90.0)

            # Choose Output through the real button and modal directory dialog.
            out = work / "GUI Out 输出"
            out.mkdir()
            click_pick(window.choose_output_btn, "directory", [], str(out))
            report["output_edit_after_dialog"] = window.output_edit.text()
            report["convert_enabled_after_output"] = window.convert_btn.isEnabled()

            # Convert Selected button.
            QTest.mouseClick(window.convert_btn, Qt.LeftButton)
            report["during_conversion_visible_windows"] = _visible_windows(app)
            report["conversion_batch"] = _run(app, window, window.controller.rows, timeout=180.0)
            report["progress_after_conversion"] = {"max": window.progress_bar.maximum(), "value": window.progress_bar.value()}
            report["status_after_conversion"] = window.status_label.text()
            report["output_entries"] = sorted(p.name for p in out.iterdir())
            report["output_output_dirs"] = sorted(p.name for p in out.iterdir() if p.is_dir())
            _capture_screenshot(app, window, report, "after_conversion", artifact_dir)

            # Make ESP through the real button, modal dialog, Generate button and result message box.
            esp_path = work / "GUITest.esp"
            esp_record: Dict[str, Any] = {"path": str(esp_path)}
            def drive_make_esp():
                dlg = QApplication.activeModalWidget()
                if dlg is None or type(dlg).__name__ != "MakeEspDialog":
                    QTimer.singleShot(80, drive_make_esp)
                    return
                try:
                    _capture_screenshot(app, dlg, report, "make_esp_dialog", artifact_dir)
                    esp_record["hkx_count"] = dlg.hkx_list.count()
                    esp_record["stage_checked"] = dlg.stage_check.isChecked()
                    esp_record["meshes_dir"] = dlg.meshes_edit.text()
                    clipboard = QApplication.clipboard()
                    clipboard.setText(str(esp_path))
                    QTest.mouseClick(dlg.esp_edit, Qt.LeftButton)
                    QTest.keyClick(dlg.esp_edit, Qt.Key_A, Qt.ControlModifier)
                    QTest.keyClick(dlg.esp_edit, Qt.Key_V, Qt.ControlModifier)
                    app.processEvents()
                    if dlg.esp_edit.text() != str(esp_path):
                        dlg.esp_edit.setText(str(esp_path))
                    esp_record["typed_input_method"] = "clipboard-paste" if dlg.esp_edit.text() == str(esp_path) else "setText-fallback"
                    action: Dict[str, Any] = {"click_button": QMessageBox.Ok}
                    QTimer.singleShot(150, lambda: _auto_dismiss_message_box(action))
                    QTest.mouseClick(dlg.generate_btn, Qt.LeftButton)
                    app.processEvents()
                    esp_record["message_box"] = action
                    esp_record["preview_after"] = dlg.preview.toPlainText()
                    esp_record["esp_exists"] = esp_path.is_file()
                    meshes_text = dlg.meshes_edit.text().strip()
                    meshes_root = Path(meshes_text) if meshes_text else None
                    esp_record["staged_files"] = (
                        sorted(p.relative_to(meshes_root).as_posix() for p in meshes_root.rglob("*.hkx"))
                        if meshes_root is not None and meshes_root.is_dir()
                        else []
                    )
                finally:
                    if dlg.isVisible():
                        dlg.close()
                    app.processEvents()
            QTimer.singleShot(120, drive_make_esp)
            QTest.mouseClick(window.make_esp_btn, Qt.LeftButton)
            app.processEvents()
            report["make_esp"] = esp_record

            # Error message presentation: invoking Convert Selected with nothing eligible.
            window._clear_list()
            action = {"click_button": QMessageBox.Ok}
            QTimer.singleShot(150, lambda: _auto_dismiss_message_box(action))
            window._start_conversion()
            app.processEvents()
            report["nothing_eligible_dialog"] = action

            # Open Session Log button: verify valid local log URL reaches QDesktopServices.
            opened: Dict[str, Any] = {}
            with patch("Generalized.gui.app.QDesktopServices.openUrl", side_effect=lambda url: opened.setdefault("url", url.toString()) or True):
                QTest.mouseClick(window.open_log_btn, Qt.LeftButton)
                app.processEvents()
            report["open_log_url"] = opened.get("url")
            report["log_file_exists"] = window.log_path.is_file()
            _capture_screenshot(app, window, report, "final", artifact_dir)

        elif scenario == "esp_gui":
            from PySide6.QtCore import QTimer
            from PySide6.QtWidgets import QMessageBox
            from .esp_dialog import MakeEspDialog
            cfg_path = os.environ.get("SAFF_SELFTEST_ESP_CONFIG", "").strip()
            if not cfg_path or not Path(cfg_path).is_file():
                report["error"] = "SAFF_SELFTEST_ESP_CONFIG must point to a JSON config"
                report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
                window.close()
                return 2
            cfg = json.loads(Path(cfg_path).read_text(encoding="utf-8-sig"))
            hkx = [str(Path(p)) for p in cfg.get("hkx", [])]
            meshes = cfg.get("meshes_dir")
            initial_meshes = meshes if cfg.get("stage") else None
            dlg = MakeEspDialog(window, initial_hkx=hkx, log=window._append_log, initial_meshes_dir=initial_meshes)
            if meshes:
                dlg.meshes_edit.setText(str(meshes))
            dlg.show()
            app.processEvents()
            if cfg.get("create", True) and dlg.update_radio.isChecked():
                QTest.mouseClick(dlg.create_radio, Qt.LeftButton)
            if not cfg.get("create", True) and not dlg.update_radio.isChecked():
                QTest.mouseClick(dlg.update_radio, Qt.LeftButton)
            if cfg.get("esl", False) and not dlg.esl_check.isChecked():
                dlg.esl_check.setChecked(True)
                QTest.mouseClick(dlg.esl_check, Qt.LeftButton)
                dlg.esl_check.setChecked(True)
            if not cfg.get("esl", False) and dlg.esl_check.isChecked():
                dlg.esl_check.setChecked(False)
            if cfg.get("stage", False) and not dlg.stage_check.isChecked():
                QTest.mouseClick(dlg.stage_check, Qt.LeftButton)
            if cfg.get("esp_path"):
                dlg.esp_edit.setText(str(cfg["esp_path"]))
            app.processEvents()
            _capture_screenshot(app, dlg, report, "dialog", artifact_dir)
            report["dialog_inputs"] = {
                "hkx_count": dlg.hkx_list.count(),
                "create_checked": dlg.create_radio.isChecked(),
                "update_checked": dlg.update_radio.isChecked(),
                "esl_checked": dlg.esl_check.isChecked(),
                "stage_checked": dlg.stage_check.isChecked(),
                "meshes_dir": dlg.meshes_edit.text(),
                "esp_path": dlg.esp_edit.text(),
                "preview_before": dlg.preview.toPlainText(),
            }
            action: Dict[str, Any] = {"click_button": QMessageBox.Ok}
            QTimer.singleShot(150, lambda: _auto_dismiss_message_box(action))
            QTest.mouseClick(dlg.generate_btn, Qt.LeftButton)
            app.processEvents()
            report["message_box"] = action
            report["preview_after"] = dlg.preview.toPlainText()
            esp_path = Path(cfg.get("esp_path", "")) if cfg.get("esp_path") else None
            report["esp_exists"] = bool(esp_path and esp_path.is_file())
            report["esp_bytes"] = esp_path.stat().st_size if esp_path and esp_path.is_file() else None
            _capture_screenshot(app, dlg, report, "after_generate", artifact_dir)
            dlg.close()
            app.processEvents()

        else:
            report["error"] = f"Unknown selftest scenario: {scenario}"
            report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
            window.close()
            return 2
    except Exception as exc:
        import traceback
        report["exception"] = traceback.format_exc()
    finally:
        report["console_watcher"] = console_watcher.stop()
        try:
            if window.isVisible():
                window.close()
                app.processEvents()
        except Exception:
            pass
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0


def main(args: Optional[List[str]] = None) -> int:
    return run_selftest(list(sys.argv[1:] if args is None else args))



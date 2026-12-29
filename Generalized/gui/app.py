"""Public Qt main window for the Skyrim to Fallout 4 animation converter.

This module imports PySide6 and is a thin view over
Generalized.gui.controller, exposing the vanilla Fallout 4 Standard95
workflow and framework-neutral annotation editing.
"""

from __future__ import annotations

import os
import platform
import sys
import threading
import time
import traceback
import faulthandler
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QEvent, QObject, QThread, Qt, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMenuBar,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from . import __version__ as GUI_VERSION
from .branding import APP_NAME, FULL_PRODUCT_NAME, VERSION, WINDOW_CREDIT
from .controller import BackendAdapter, BatchController, PUBLIC_GUI_TARGET
from .icons import app_icon, default_logs_dir

COLUMNS = ["Include", "File", "Inspection", "Source", "Tracks", "Result"]
COL_INCLUDE, COL_FILE, COL_INSPECTION, COL_SOURCE, COL_TRACKS, COL_RESULT = range(6)


class BatchWorker(QObject):
    row_updated = Signal(int)
    progress = Signal(int, int, str)
    finished = Signal(dict)
    failed = Signal(str)

    def __init__(self, controller: BatchController, mode: str, output_root: Optional[str] = None) -> None:
        super().__init__()
        self.controller = controller
        self.mode = mode
        self.output_root = output_root
        self._rows_snapshot = list(controller.rows)

    def run(self) -> None:
        try:
            if self.mode == "inspect":
                def on_row(row):
                    idx = self._rows_snapshot.index(row) if row in self._rows_snapshot else -1
                    if idx >= 0:
                        self.row_updated.emit(idx)
                self.controller.inspect_rows(self._rows_snapshot, on_row=on_row)
                summary = self.controller.batch_summary(self._rows_snapshot)
                summary["mode"] = "inspection"
                self.finished.emit(summary)
            elif self.mode == "convert":
                if self.output_root:
                    self.controller.set_output_root(self.output_root)
                eligible = self.controller.eligible_rows()
                def on_row(row):
                    idx = self.controller.rows.index(row) if row in self.controller.rows else -1
                    if idx >= 0:
                        self.row_updated.emit(idx)
                def on_progress(done, total, row):
                    self.progress.emit(done, total, row.filename)
                summary = self.controller.convert_rows(eligible, on_row=on_row, on_progress=on_progress)
                summary_path = self.controller.adapter.session_dir / "reports" / "batch-summary.json"
                try:
                    self.controller.write_batch_summary(summary_path)
                    summary["batch_summary_path"] = str(summary_path)
                except Exception:
                    self.controller._log(traceback.format_exc())
                summary["mode"] = "conversion"
                self.finished.emit(summary)
            else:
                raise ValueError(f"Unknown worker mode: {self.mode}")
        except Exception:
            details = traceback.format_exc()
            try:
                self.controller._log(details)
            except Exception:
                pass
            self.failed.emit(details)


class MainWindow(QMainWindow):
    log_message = Signal(str)

    def __init__(self, controller: Optional[BatchController] = None, log_path: Optional[Path] = None) -> None:
        super().__init__()
        self._gui_thread_id = threading.get_ident()
        self._log_lock = threading.Lock()
        self._diagnostic_lock = threading.Lock()
        if log_path is None:
            self.log_path = default_logs_dir() / "saff-session.log"
        else:
            self.log_path = Path(log_path)
        self._ensure_log_parents()
        self.diagnostics_path = self.log_path.with_name(self.log_path.stem + "-diagnostics.log")
        self._fault_file = None
        try:
            self.diagnostics_path.parent.mkdir(parents=True, exist_ok=True)
            self._fault_file = self.diagnostics_path.open("a", encoding="utf-8")
            faulthandler.enable(file=self._fault_file, all_threads=True)
        except Exception:
            pass
        self.log_message.connect(self._append_log_widget, Qt.QueuedConnection)
        if controller is None:
            controller = BatchController(
                adapter=BackendAdapter(target=PUBLIC_GUI_TARGET, isolated_inspection=True, checkpoint=self._checkpoint),
                log=self._append_log,
                checkpoint=self._checkpoint,
            )
            controller.adapter.isolated_inspection = True
        else:
            controller._log = self._append_log
            controller._checkpoint = self._checkpoint
            controller.adapter._checkpoint = self._checkpoint
        self.setWindowTitle(FULL_PRODUCT_NAME)
        self.setWindowIcon(app_icon())
        self.resize(980, 640)
        self.setAcceptDrops(True)
        self.controller = controller
        self._thread: Optional[QThread] = None
        self._worker: Optional[BatchWorker] = None
        self._output_dir = ""
        self._build_ui()
        self._log_session_start()
        self._refresh_table()
        self._update_convert_enabled()

    def _ensure_log_parents(self) -> None:
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

    def _append_log(self, message: str) -> None:
        line = str(message)
        with self._log_lock:
            try:
                self._ensure_log_parents()
                with self.log_path.open("a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
            except OSError:
                pass
        if threading.get_ident() == self._gui_thread_id:
            self._append_log_widget(line)
        else:
            self.log_message.emit(line)

    def _append_log_widget(self, line: str) -> None:
        box = getattr(self, "log_box", None)
        if box is not None:
            box.append(line)

    def _checkpoint(self, event: str) -> None:
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} pid={os.getpid()} tid={threading.get_ident()} {event}\n"
        with self._diagnostic_lock:
            try:
                self._ensure_log_parents()
                with self.diagnostics_path.open("a", encoding="utf-8") as handle:
                    handle.write(line)
            except OSError:
                pass

    def _log_session_start(self) -> None:
        self._append_log(f"{APP_NAME} {GUI_VERSION} started")
        self._append_log(f"Python {platform.python_version()} ({sys.executable})")
        java = self.controller.resolved_java()
        self._append_log(f"Java: {java if java else 'NOT FOUND - Java 25 required'}")
        self._append_log(f"Target: Standard95 / Vanilla Fallout 4 ({self.controller.target})")
        if java is None:
            self.status_label.setText("Java 25 is required to convert animations. Install Java 25 and restart the converter.")

    def _build_ui(self) -> None:
        menu_bar = QMenuBar(self)
        help_menu = QMenu("&Help", menu_bar)
        self.about_action = QAction(f"About {APP_NAME}", self)
        self.about_action.triggered.connect(self._open_about)
        help_menu.addAction(self.about_action)
        menu_bar.addMenu(help_menu)
        self.setMenuBar(menu_bar)

        status_bar = QStatusBar(self)
        credit = QLabel(WINDOW_CREDIT)
        credit.setToolTip(f"{APP_NAME} {VERSION} · {FULL_PRODUCT_NAME}")
        status_bar.addPermanentWidget(credit)
        self.credit_label = credit
        self.setStatusBar(status_bar)

        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)

        self.main_content = QWidget()
        main_layout = QVBoxLayout(self.main_content)
        main_layout.setContentsMargins(0, 0, 0, 0)

        add_row = QHBoxLayout()
        self.add_files_btn = QPushButton("Add Files")
        self.add_folder_btn = QPushButton("Add Folder")
        self.remove_btn = QPushButton("Remove Selected")
        self.clear_btn = QPushButton("Clear List")
        self.select_all_btn = QPushButton("Select All")
        self.select_none_btn = QPushButton("Select None")
        for button in (self.add_files_btn, self.add_folder_btn, self.remove_btn, self.clear_btn, self.select_all_btn, self.select_none_btn):
            add_row.addWidget(button)
        add_row.addStretch()
        main_layout.addLayout(add_row)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(36)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        for column, width in (
            (COL_INCLUDE, 65),
            (COL_FILE, 250),
            (COL_INSPECTION, 220),
            (COL_SOURCE, 100),
            (COL_TRACKS, 65),
            (COL_RESULT, 180),
        ):
            self.table.setColumnWidth(column, width)
        self.table.itemSelectionChanged.connect(self._show_selected_details)
        self.table.itemClicked.connect(self._on_table_clicked)
        self.table.setMinimumHeight(150)
        for drop_target in (self.table, self.table.viewport()):
            drop_target.setAcceptDrops(True)
            drop_target.installEventFilter(self)

        self.details = QTextEdit()
        self.details.setReadOnly(True)
        self.details.setMinimumHeight(70)
        self.details.setPlaceholderText("Select a row to see source details, warnings and conversion results.")

        self.table_details_splitter = QSplitter(Qt.Vertical)
        self.table_details_splitter.setChildrenCollapsible(False)
        self.table_details_splitter.setHandleWidth(8)
        self.table_details_splitter.addWidget(self.table)
        self.table_details_splitter.addWidget(self.details)
        self.table_details_splitter.setStretchFactor(0, 4)
        self.table_details_splitter.setStretchFactor(1, 1)
        self.table_details_splitter.setSizes([360, 120])
        main_layout.addWidget(self.table_details_splitter, stretch=1)

        output_row = QHBoxLayout()
        output_row.addWidget(QLabel("Output folder:"))
        self.output_edit = QLineEdit()
        self.output_edit.setReadOnly(True)
        self.output_edit.setPlaceholderText("Choose where converted files will be written.")
        self.choose_output_btn = QPushButton("Choose...")
        output_row.addWidget(self.output_edit, stretch=1)
        output_row.addWidget(self.choose_output_btn)
        main_layout.addLayout(output_row)

        action_row = QHBoxLayout()
        self.inspect_btn = QPushButton("Inspect")
        self.convert_btn = QPushButton("Convert Selected")
        self.cancel_btn = QPushButton("Cancel Remaining")
        self.convert_btn.setDefault(True)
        self.make_esp_btn = QPushButton("Make ESP")
        self.edit_annotations_btn = QPushButton("Edit Annotations")
        for button in (self.inspect_btn, self.convert_btn, self.cancel_btn, self.make_esp_btn, self.edit_annotations_btn):
            action_row.addWidget(button)
        self.open_log_btn = QPushButton("Open Session Log")
        self.about_btn = QPushButton("About")
        self.about_btn.setToolTip(f"About {APP_NAME} {VERSION}")
        action_row.addWidget(self.open_log_btn)
        action_row.addWidget(self.about_btn)
        action_row.addStretch()
        main_layout.addLayout(action_row)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        main_layout.addWidget(self.progress_bar)
        self.status_label = QLabel("Add HKX files or a folder to begin.")
        main_layout.addWidget(self.status_label)
        self.main_content.setMinimumHeight(260)

        self.log_panel = QWidget()
        log_layout = QVBoxLayout(self.log_panel)
        log_layout.setContentsMargins(0, 0, 0, 0)
        log_group = QPushButton("Session log")
        log_group.setEnabled(False)
        log_layout.addWidget(log_group)
        self.log_box = QTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMinimumHeight(60)
        log_layout.addWidget(self.log_box, stretch=1)
        self.log_panel.setMinimumHeight(80)

        self.main_log_splitter = QSplitter(Qt.Vertical)
        self.main_log_splitter.setChildrenCollapsible(False)
        self.main_log_splitter.setHandleWidth(8)
        self.main_log_splitter.addWidget(self.main_content)
        self.main_log_splitter.addWidget(self.log_panel)
        self.main_log_splitter.setStretchFactor(0, 5)
        self.main_log_splitter.setStretchFactor(1, 1)
        self.main_log_splitter.setSizes([500, 140])
        root_layout.addWidget(self.main_log_splitter)

        self.details.setPlainText("Select a row after inspection or conversion to see full details.")
        self.add_files_btn.clicked.connect(self._add_files)
        self.add_folder_btn.clicked.connect(self._add_folder)
        self.remove_btn.clicked.connect(self._remove_selected)
        self.clear_btn.clicked.connect(self._clear_list)
        self.select_all_btn.clicked.connect(lambda: self._set_all(True))
        self.select_none_btn.clicked.connect(lambda: self._set_all(False))
        self.choose_output_btn.clicked.connect(self._choose_output)
        self.inspect_btn.clicked.connect(self._start_inspection)
        self.convert_btn.clicked.connect(self._start_conversion)
        self.cancel_btn.clicked.connect(self._cancel_remaining)
        self.make_esp_btn.clicked.connect(self._open_make_esp)
        self.edit_annotations_btn.clicked.connect(self._open_annotation_editor)
        self.open_log_btn.clicked.connect(self._open_log)
        self.about_btn.clicked.connect(self._open_about)
        self._update_running_state(False)

    def _refresh_table(self) -> None:
        self.table.setRowCount(len(self.controller.rows))
        for idx, row in enumerate(self.controller.rows):
            check = QTableWidgetItem()
            check.setCheckState(Qt.Checked if row.included else Qt.Unchecked)
            check.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(idx, COL_INCLUDE, check)
            name_item = QTableWidgetItem(row.filename)
            name_item.setToolTip(str(row.source))
            self.table.setItem(idx, COL_FILE, name_item)
            self.table.setItem(idx, COL_INSPECTION, QTableWidgetItem(str(row.inspection)))
            self.table.setItem(idx, COL_SOURCE, QTableWidgetItem(str(row.kind)))
            tracks = "" if row.track_count is None else str(row.track_count)
            self.table.setItem(idx, COL_TRACKS, QTableWidgetItem(tracks))
            self.table.setItem(idx, COL_RESULT, QTableWidgetItem(row.status_text()))

    def _refresh_row(self, index: int) -> None:
        if index < 0 or index >= len(self.controller.rows):
            return
        row = self.controller.rows[index]
        check = self.table.item(index, COL_INCLUDE)
        if check is not None:
            check.setCheckState(Qt.Checked if row.included else Qt.Unchecked)
        self.table.setItem(index, COL_INSPECTION, QTableWidgetItem(str(row.inspection)))
        self.table.setItem(index, COL_SOURCE, QTableWidgetItem(str(row.kind)))
        self.table.setItem(index, COL_TRACKS, QTableWidgetItem("" if row.track_count is None else str(row.track_count)))
        self.table.setItem(index, COL_RESULT, QTableWidgetItem(row.status_text()))
        self._update_convert_enabled()

    def _on_table_clicked(self, item) -> None:
        if item.column() == COL_INCLUDE:
            row_idx = item.row()
            if 0 <= row_idx < len(self.controller.rows):
                self.controller.set_included(self.controller.rows[row_idx], item.checkState() == Qt.Checked)
                self._update_convert_enabled()
        self._show_selected_details()

    def _show_selected_details(self) -> None:
        selected = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not selected:
            return
        idx = selected[0].row()
        if 0 <= idx < len(self.controller.rows):
            self.details.setPlainText("\n".join(self.controller.rows[idx].detail_lines()))

    def _selected_rows(self):
        rows = []
        for index in self.table.selectionModel().selectedRows():
            r = index.row()
            if 0 <= r < len(self.controller.rows):
                rows.append(self.controller.rows[r])
        return rows

    @staticmethod
    def _local_drop_paths(mime) -> list[str]:
        if mime is None or not mime.hasUrls():
            return []
        paths: list[str] = []
        for url in mime.urls():
            if url.isLocalFile():
                local = url.toLocalFile()
                if local:
                    paths.append(local)
        return paths

    def _drag_paths_accepted(self, event) -> bool:
        paths = self._local_drop_paths(event.mimeData())
        usable = []
        for raw in paths:
            try:
                path = Path(raw)
                if path.is_dir():
                    usable.append(path)
                elif path.is_file() and path.suffix.lower() == ".hkx":
                    usable.append(path)
            except OSError:
                continue
        if not usable:
            event.ignore()
            return False
        if self._thread is not None and self._thread.isRunning():
            event.ignore()
            self.status_label.setText("Wait for the current batch to finish before dropping more files.")
            return False
        event.acceptProposedAction()
        return True

    def _drop_local_paths(self, event) -> bool:
        if not self._drag_paths_accepted(event):
            return True
        paths = self._local_drop_paths(event.mimeData())
        event.acceptProposedAction()
        self._add_paths(paths)
        return True

    def eventFilter(self, watched, event):
        if watched in (self.table, self.table.viewport()):
            if event.type() in (QEvent.DragEnter, QEvent.DragMove):
                self._drag_paths_accepted(event)
                return True
            if event.type() == QEvent.Drop:
                return self._drop_local_paths(event)
        return super().eventFilter(watched, event)

    def dragEnterEvent(self, event) -> None:
        self._drag_paths_accepted(event)

    def dragMoveEvent(self, event) -> None:
        self._drag_paths_accepted(event)

    def dropEvent(self, event) -> None:
        self._drop_local_paths(event)

    def _add_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Add HKX animations", "", "HKX animations (*.hkx *.HKX);;All files (*)")
        if files:
            self._add_paths(files)

    def _add_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Add folder of HKX animations")
        if folder:
            self._add_paths([folder])

    def _add_paths(self, paths) -> None:
        added = self.controller.add_paths(paths)
        self._refresh_table()
        if added:
            self.status_label.setText(f"Added {len(added)} animation(s). Inspecting...")
            self._start_inspection_for(added)
        else:
            self.status_label.setText("No new HKX files were added (duplicates are ignored).")

    def _remove_selected(self) -> None:
        rows = self._selected_rows()
        if rows:
            self.controller.remove_rows(rows)
            self._refresh_table()
            self._update_convert_enabled()
            self.status_label.setText(f"Removed {len(rows)} row(s).")

    def _clear_list(self) -> None:
        self.controller.clear()
        self._refresh_table()
        self._update_convert_enabled()
        self.status_label.setText("List cleared.")

    def _set_all(self, included: bool) -> None:
        if included:
            self.controller.select_all_eligible()
        else:
            self.controller.set_all_included(False)
        self._refresh_table()
        self._update_convert_enabled()

    def _choose_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose output folder", self._output_dir or "")
        if folder:
            self._output_dir = folder
            self.output_edit.setText(folder)
            try:
                self.controller.set_output_root(folder)
            except Exception as exc:
                QMessageBox.warning(self, "Output folder", str(exc))
            self._update_convert_enabled()
            self.status_label.setText(f"Output folder: {folder}")

    def _open_make_esp(self) -> None:
        try:
            from .esp_dialog import MakeEspDialog
            from ..esp_tools import infer_gnam
            from .controller import ResultState
            converted = [
                str(row.output_path)
                for row in self.controller.rows
                if row.result in (ResultState.SUCCESS, ResultState.SUCCESS_WITH_WARNINGS)
                and row.output_path
                and Path(row.output_path).is_file()
            ]
            selected = [
                str(row.output_path)
                for row in self._selected_rows()
                if row.output_path and Path(row.output_path).is_file()
            ]
            initial = selected or converted
            initial_meshes = None
            if initial and all(infer_gnam(Path(path)) is None for path in initial):
                initial_meshes = str(Path(initial[0]).parent / "Meshes")
            dialog = MakeEspDialog(self, initial_hkx=initial, log=self._append_log, initial_meshes_dir=initial_meshes)
            dialog.exec()
        except Exception:
            details = traceback.format_exc()
            self._append_log(details)
            QMessageBox.warning(self, "Make ESP", "Could not open Make ESP. See the session log for details.")

    def _open_annotation_editor(self) -> None:
        try:
            from .annotation_dialog import AnnotationDialog
            from .controller import ResultState
            converted = [
                str(row.output_path)
                for row in self.controller.rows
                if row.result in (ResultState.SUCCESS, ResultState.SUCCESS_WITH_WARNINGS)
                and row.output_path
                and Path(row.output_path).is_file()
            ]
            selected = [
                str(row.output_path)
                for row in self._selected_rows()
                if row.output_path and Path(row.output_path).is_file()
            ]
            dialog = AnnotationDialog(self, initial_hkx=selected or converted, log=self._append_log)
            dialog.exec()
        except Exception:
            details = traceback.format_exc()
            self._append_log(details)
            QMessageBox.warning(self, "Edit Annotations", "Could not open the annotation editor. See the session log for details.")

    def _open_about(self) -> None:
        try:
            from .about_dialog import AboutDialog
            AboutDialog(self).exec()
        except Exception:
            details = traceback.format_exc()
            self._append_log(details)
            QMessageBox.warning(self, f"About {APP_NAME}", "Could not open the About dialog. See the session log for details.")

    def _open_log(self) -> None:
        try:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.log_path.resolve())))
        except Exception:
            QMessageBox.information(self, "Session log", f"Log file: {self.log_path}")

    def _update_running_state(self, running: bool) -> None:
        for button in (self.add_files_btn, self.add_folder_btn, self.remove_btn, self.clear_btn, self.inspect_btn, self.convert_btn, self.choose_output_btn, self.make_esp_btn, self.edit_annotations_btn):
            button.setEnabled(not running)
        self.cancel_btn.setEnabled(running)
        if not running:
            self._update_convert_enabled()

    def _update_convert_enabled(self) -> None:
        if self._thread is not None and self._thread.isRunning():
            return
        folder_ready = bool(self._output_dir or self.controller.output_root)
        try:
            self.convert_btn.setEnabled(bool(self.controller.eligible_rows()) and folder_ready)
        except Exception:
            pass

    def _start_worker(self, mode: str, output_root: Optional[str] = None, rows=None) -> None:
        if self._thread is not None and self._thread.isRunning():
            return
        thread = QThread(self)
        worker = BatchWorker(self.controller, mode, output_root=output_root)
        if rows is not None:
            worker._rows_snapshot = list(rows)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.row_updated.connect(self._on_worker_row, Qt.QueuedConnection)
        worker.progress.connect(self._on_worker_progress, Qt.QueuedConnection)
        worker.finished.connect(self._on_worker_finished, Qt.QueuedConnection)
        worker.failed.connect(self._on_worker_failed, Qt.QueuedConnection)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        self._thread = thread
        self._worker = worker
        self._checkpoint(f"batch_worker_start:mode={mode}")
        self._update_running_state(True)
        thread.start()

    def _start_inspection(self) -> None:
        self._start_inspection_for(list(self.controller.rows))

    def _start_inspection_for(self, rows) -> None:
        if not rows:
            return
        self.status_label.setText("Inspecting animations...")
        self._start_worker("inspect", rows=rows)

    def _start_conversion(self) -> None:
        eligible = self.controller.eligible_rows()
        if not eligible:
            QMessageBox.information(self, "Convert Selected", "Nothing is eligible to convert. Inspect the files and tick at least one compatible row.")
            return
        output = self._output_dir or (str(self.controller.output_root) if self.controller.output_root else "")
        if not output:
            QMessageBox.information(self, "Convert Selected", "Choose an output folder first.")
            return
        if self.controller.resolved_java() is None:
            QMessageBox.information(self, "Convert Selected", "Java 25 is required to convert animations. Install Java 25 and restart the converter.")
            return
        ineligible = self.controller.ineligible_checked_rows()
        detail = f"Convert {len(eligible)} animation(s) to:\n{output}\n\nTarget: Vanilla Fallout 4 (Standard95)"
        if ineligible:
            detail += f"\n\n{len(ineligible)} checked row(s) will be skipped because they are not compatible."
        self.status_label.setText("Converting...")
        self._start_worker("convert", output_root=output)

    def _cancel_remaining(self) -> None:
        mode = self.controller.running_mode
        if mode == "inspection":
            self.status_label.setText("Cancelling inspection...")
        elif mode == "conversion":
            self.status_label.setText("Cancellation requested. The current conversion will stop at a safe point.")
        else:
            self.status_label.setText("Cancellation requested.")
        self.controller.request_cancel()

    def _on_worker_row(self, index: int) -> None:
        self._checkpoint(f"gui_row_slot_begin:index={index}")
        self._refresh_row(index)
        self._checkpoint(f"gui_row_slot_end:index={index}")

    def _on_worker_progress(self, done: int, total: int, name: str) -> None:
        if total > 0:
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(done)
        self.status_label.setText(f"{done} of {total}: {name}")

    def _on_worker_finished(self, summary: dict) -> None:
        self._checkpoint(f"gui_batch_finished_slot:mode={summary.get('mode') if isinstance(summary, dict) else None}")
        self._refresh_table()
        self._update_running_state(False)
        self._thread = None
        self._worker = None
        if isinstance(summary, dict) and summary.get("mode") == "inspection":
            cancelled = sum(1 for row in self.controller.rows if row.inspection.value == "Cancelled")
            if cancelled:
                self.status_label.setText(f"Inspection cancelled. {cancelled} row(s) cancelled.")
                self._append_log(f"Inspection cancelled: {cancelled} row(s).")
                self._update_convert_enabled()
                return
        counts = summary.get("counts", {}) if isinstance(summary, dict) else {}
        if counts:
            parts = ", ".join(f"{k}: {v}" for k, v in counts.items())
            self.status_label.setText(f"Done. {parts}")
        else:
            self.status_label.setText("Inspection complete. Choose an output folder, then Convert Selected." if self.controller.eligible_rows() and not (self._output_dir or self.controller.output_root) else "Inspection complete.")
        self._append_log(f"Batch finished: {summary}")
        self._update_convert_enabled()

    def _on_worker_failed(self, details: str) -> None:
        self._checkpoint("gui_batch_failed_slot")
        self._refresh_table()
        self._update_running_state(False)
        self._thread = None
        self._worker = None
        self._append_log(details)
        short = details.strip().splitlines()[-1] if details.strip() else "Unknown error"
        self.status_label.setText(f"A batch error occurred. See the session log. Last line: {short}")
        QMessageBox.warning(self, "Batch error", f"A batch operation failed.\n\n{short}\n\nFull details were written to the session log.")

    def closeEvent(self, event) -> None:
        if self._thread is not None and self._thread.isRunning():
            mode = self.controller.running_mode
            if mode == "inspection":
                self._append_log("Close requested during inspection; cancelling and terminating active inspection worker.")
                self.status_label.setText("Cancelling inspection...")
                self.controller.request_cancel()
                self.controller.adapter.shutdown_inspection()
                self._thread.quit()
                if not self._thread.wait(3000):
                    self._append_log("Inspection thread did not stop within 3 s; forcing termination.")
                    self.controller.adapter.shutdown_inspection()
                    self._thread.terminate()
                    self._thread.wait(1000)
                self._thread = None
                self._worker = None
                self._close_diagnostics()
                event.accept()
                return
            self._append_log("Close requested during conversion; requesting cooperative cancellation.")
            self.status_label.setText("Cancellation requested. The current conversion will stop at a safe point.")
            self.controller.request_cancel()
            self._thread.quit()
            if self._thread.wait(5000):
                self._thread = None
                self._worker = None
                self._close_diagnostics()
                event.accept()
                return
            self._append_log("Conversion did not stop within 5 s; closing window and terminating background thread.")
            self._thread.terminate()
            self._thread.wait(1000)
            self._thread = None
            self._worker = None
            self._close_diagnostics()
            event.accept()
            return
        self._close_diagnostics()
        super().closeEvent(event)

    def _close_diagnostics(self) -> None:
        try:
            faulthandler.disable()
        except Exception:
            pass
        handle = getattr(self, "_fault_file", None)
        self._fault_file = None
        if handle is not None:
            try:
                handle.close()
            except Exception:
                pass


def configure_application(app: QApplication) -> None:
    """Configure Qt application identity without appending a title suffix.

    On Windows Qt appends ``applicationDisplayName`` to native window titles, so
    it is deliberately left empty; the window title already carries the full
    product name and version identity is shown in the status bar and About
    dialog.
    """
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName("")
    app.setApplicationVersion(VERSION)
    app.setWindowIcon(app_icon())


def launch(argv=None) -> int:
    app = QApplication(argv if argv else sys.argv)
    configure_application(app)
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(launch())

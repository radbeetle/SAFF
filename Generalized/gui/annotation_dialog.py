"""Compact generic annotation-name editor dialog.

Lists unique annotation event names with occurrence counts, supports individual
renames and batch Find/Replace, previews changes, resets or cancels, and writes
edited copies without ever overwriting original HKX files. Payloads after the
first '.' are preserved unless the user explicitly enables full-text mode.
"""
from __future__ import annotations

import traceback
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem,
    QTextEdit, QVBoxLayout,
)

from ..annotation_editor import (
    AnnotationEditRules, build_plan, edit_hkx, scan_hkx,
)
from .icons import app_icon


class AnnotationDialog(QDialog):
    def __init__(self, parent=None, initial_hkx: Optional[List[str]] = None, log=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Edit HKX Annotation Names")
        self.setWindowIcon(app_icon())
        self.resize(820, 620)
        self._log = log or (lambda _m: None)
        self._scans: Dict[str, Dict] = {}
        self._build_ui()
        if initial_hkx:
            self.add_hkx(initial_hkx)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.addWidget(QLabel("HKX files (Skyrim LE/SE or Fallout 4):"))
        file_row = QHBoxLayout()
        self.add_btn = QPushButton("Add HKX")
        self.remove_btn = QPushButton("Remove Selected")
        self.scan_btn = QPushButton("Scan")
        self.clear_btn = QPushButton("Clear")
        for btn in (self.add_btn, self.remove_btn, self.scan_btn, self.clear_btn):
            file_row.addWidget(btn)
        file_row.addStretch()
        root.addLayout(file_row)
        self.file_list = QTableWidget(0, 1)
        self.file_list.setHorizontalHeaderLabels(["File"])
        self.file_list.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.file_list.setSelectionBehavior(QTableWidget.SelectRows)
        root.addWidget(self.file_list, stretch=1)

        root.addWidget(QLabel("Unique annotation event names (edit New name for individual rename):"))
        self.name_table = QTableWidget(0, 3)
        self.name_table.setHorizontalHeaderLabels(["Occurrences", "Current name", "New name"])
        self.name_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.name_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        root.addWidget(self.name_table, stretch=2)

        find_row = QHBoxLayout()
        find_row.addWidget(QLabel("Batch Find:"))
        self.find_edit = QLineEdit()
        find_row.addWidget(self.find_edit, stretch=1)
        find_row.addWidget(QLabel("Replace with:"))
        self.replace_edit = QLineEdit()
        find_row.addWidget(self.replace_edit, stretch=1)
        self.full_text_check = QCheckBox("Edit complete text (including payloads)")
        find_row.addWidget(self.full_text_check)
        root.addLayout(find_row)

        out_row = QHBoxLayout()
        out_row.addWidget(QLabel("Output folder:"))
        self.out_edit = QLineEdit()
        out_row.addWidget(self.out_edit, stretch=1)
        self.choose_out_btn = QPushButton("Choose...")
        out_row.addWidget(self.choose_out_btn)
        root.addLayout(out_row)

        root.addWidget(QLabel("Preview changes before applying:"))
        self.preview = QTextEdit()
        self.preview.setReadOnly(True)
        root.addWidget(self.preview, stretch=2)

        action_row = QHBoxLayout()
        self.preview_btn = QPushButton("Preview")
        self.apply_btn = QPushButton("Apply to new files")
        self.reset_btn = QPushButton("Reset")
        self.cancel_btn = QPushButton("Cancel")
        for btn in (self.preview_btn, self.apply_btn, self.reset_btn, self.cancel_btn):
            action_row.addWidget(btn)
        action_row.addStretch()
        root.addLayout(action_row)

        self.add_btn.clicked.connect(self._choose_hkx)
        self.remove_btn.clicked.connect(self._remove_selected)
        self.scan_btn.clicked.connect(self.scan)
        self.clear_btn.clicked.connect(self.clear)
        self.choose_out_btn.clicked.connect(self._choose_out)
        self.find_edit.textChanged.connect(self._preview_quiet)
        self.replace_edit.textChanged.connect(self._preview_quiet)
        self.preview_btn.clicked.connect(self.preview_changes)
        self.apply_btn.clicked.connect(self.apply)
        self.reset_btn.clicked.connect(self.reset)
        self.cancel_btn.clicked.connect(self.reject)

    def add_hkx(self, paths: List[str]) -> None:
        for raw in paths:
            text = str(Path(raw).resolve())
            if self.file_list.findItems(text, Qt.MatchExactly) == []:
                row = self.file_list.rowCount()
                self.file_list.insertRow(row)
                self.file_list.setItem(row, 0, QTableWidgetItem(text))
        self._scans.clear()

    def _choose_hkx(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Choose HKX files", "", "HKX animations (*.hkx *.HKX)")
        if files:
            self.add_hkx(files)

    def _remove_selected(self) -> None:
        for row in sorted({item.row() for item in self.file_list.selectedItems()}, reverse=True):
            self.file_list.removeRow(row)
        self._scans.clear()

    def clear(self) -> None:
        self.file_list.setRowCount(0)
        self.reset()

    def _choose_out(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose output folder", self.out_edit.text())
        if folder:
            self.out_edit.setText(folder)

    def _files(self) -> List[str]:
        return [self.file_list.item(i, 0).text() for i in range(self.file_list.rowCount())]

    def _rules(self) -> AnnotationEditRules:
        individual = {}
        for row in range(self.name_table.rowCount()):
            current = self.name_table.item(row, 1).text()
            widget = self.name_table.cellWidget(row, 2)
            new = widget.text().strip() if widget is not None else current
            if new and new != current:
                individual[current] = new
        return AnnotationEditRules(individual=individual, find=self.find_edit.text(),
                                   replace=self.replace_edit.text(),
                                   full_text=self.full_text_check.isChecked())

    def scan(self) -> None:
        self._scans.clear()
        self.name_table.setRowCount(0)
        files = self._files()
        if not files:
            self.preview.setPlainText("Add HKX files first.")
            return
        counts: Dict[str, int] = {}
        try:
            for path in files:
                info = scan_hkx(Path(path))
                self._scans[path] = info
                for row in info["unique_names"]:
                    counts[row["name"]] = counts.get(row["name"], 0) + row["count"]
        except Exception as exc:
            self._log(f"Annotation scan failed: {traceback.format_exc()}")
            QMessageBox.warning(self, "Scan failed", str(exc))
            return
        for name, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
            row = self.name_table.rowCount()
            self.name_table.insertRow(row)
            self.name_table.setItem(row, 0, QTableWidgetItem(str(count)))
            self.name_table.setItem(row, 1, QTableWidgetItem(name))
            self.name_table.setCellWidget(row, 2, QLineEdit(name))
        self.preview.setPlainText(f"Scanned {len(files)} file(s); {len(counts)} unique event name(s).")

    def _build_plans(self, rules: AnnotationEditRules) -> Dict[str, Dict]:
        plans = {}
        for path, info in self._scans.items():
            plans[path] = build_plan(info["events"], rules)
        return plans

    def _preview_quiet(self) -> None:
        if self._scans:
            self.preview.setPlainText(self._format_preview(self._build_plans(self._rules())))

    def _format_preview(self, plans: Dict[str, Dict]) -> str:
        lines = []
        total = 0
        for path, plan in plans.items():
            lines.append(f"{Path(path).name}: {plan['changed_events']} of {plan['total_events']} events change")
            total += plan["changed_events"]
            for change in plan["changes"][:40]:
                lines.append(f"  t={change['time']}  {change['old_text']!r} -> {change['new_text']!r}")
            if len(plan["changes"]) > 40:
                lines.append(f"  ... {len(plan['changes']) - 40} more")
        if not lines:
            return "Scan HKX files first."
        return f"TOTAL: {total} event(s) would change\n" + "\n".join(lines)

    def preview_changes(self) -> None:
        if not self._scans:
            self.scan()
        if not self._scans:
            return
        self.preview.setPlainText(self._format_preview(self._build_plans(self._rules())))

    def reset(self) -> None:
        self.find_edit.clear()
        self.replace_edit.clear()
        self.full_text_check.setChecked(False)
        for row in range(self.name_table.rowCount()):
            widget = self.name_table.cellWidget(row, 2)
            if widget is not None:
                widget.setText(self.name_table.item(row, 1).text())
        self.preview.setPlainText("Rules reset.")

    def apply(self) -> None:
        if not self._scans:
            self.scan()
        rules = self._rules()
        if not rules.active():
            QMessageBox.information(self, "Edit annotation names", "No rename rules staged.")
            return
        plans = self._build_plans(rules)
        out_dir = Path(self.out_edit.text()).resolve() if self.out_edit.text().strip() else None
        lines = []
        try:
            for path, plan in plans.items():
                source = Path(path)
                target_dir = out_dir or source.parent / "saff_annotation_edits"
                target_dir.mkdir(parents=True, exist_ok=True)
                candidate = target_dir / (source.stem + "_edited.hkx")
                index = 1
                while candidate.exists():
                    candidate = target_dir / (source.stem + f"_edited_{index}.hkx")
                    index += 1
                result = edit_hkx(source, candidate, rules, plan=plan)
                lines.append(f"{candidate.name}: {result['plan']['changed_events']} changes")
        except Exception as exc:
            self._log(f"Annotation edit failed: {traceback.format_exc()}")
            QMessageBox.warning(self, "Apply failed", str(exc))
            return
        self.preview.setPlainText("Applied:\n" + "\n".join(lines))
        QMessageBox.information(self, "Edit annotation names", "Wrote edited copies:\n" + "\n".join(lines))

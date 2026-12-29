"""Compact Make ESP dialog for general Fallout 4 IDLE/ESP authoring."""
from __future__ import annotations
from pathlib import Path
from typing import Callable, List, Optional
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QMessageBox, QPushButton, QTextEdit, QVBoxLayout,
)
from ..esp_tools import build_esp, editor_id_for, infer_gnam, EspPlan, EspResult
from .icons import app_icon

class MakeEspDialog(QDialog):
    def __init__(self, parent=None, initial_hkx: Optional[List[str]] = None, log: Optional[Callable[[str], None]] = None, initial_meshes_dir: Optional[str] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Make ESP - Create / Update IDLE Plugin")
        self.setWindowIcon(app_icon())
        self.resize(720, 520)
        self._log = log or (lambda _m: None)
        self._build_ui()
        if initial_meshes_dir:
            self.meshes_edit.setText(initial_meshes_dir)
            self.stage_check.setChecked(True)
        if initial_hkx:
            self.add_hkx(initial_hkx)
        self._refresh_preview()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        row = QHBoxLayout()
        self.add_hkx_btn = QPushButton("Add HKX")
        self.clear_hkx_btn = QPushButton("Clear")
        row.addWidget(self.add_hkx_btn)
        row.addWidget(self.clear_hkx_btn)
        row.addStretch()
        root.addLayout(row)
        self.hkx_list = QListWidget()
        root.addWidget(self.hkx_list, stretch=1)

        mode_row = QHBoxLayout()
        self.create_radio = QCheckBox("Create new ESP")
        self.create_radio.setChecked(True)
        self.update_radio = QCheckBox("Update existing ESP")
        mode_row.addWidget(self.create_radio)
        mode_row.addWidget(self.update_radio)
        mode_row.addStretch()
        root.addLayout(mode_row)

        esp_row = QHBoxLayout()
        esp_row.addWidget(QLabel("ESP path:"))
        self.esp_edit = QLineEdit()
        self.esp_edit.setPlaceholderText("Choose where the .esp will be created or updated.")
        self.choose_esp_btn = QPushButton("Choose...")
        esp_row.addWidget(self.esp_edit, stretch=1)
        esp_row.addWidget(self.choose_esp_btn)
        root.addLayout(esp_row)

        self.esl_check = QCheckBox("ESL-flagged ESP (never compacts FormIDs)")
        root.addWidget(self.esl_check)

        mesh_row = QHBoxLayout()
        mesh_row.addWidget(QLabel("Staging Meshes directory:"))
        self.meshes_edit = QLineEdit()
        self.meshes_edit.setPlaceholderText("Optional. Inferred automatically from Data\\Meshes paths.")
        self.choose_meshes_btn = QPushButton("Choose...")
        self.stage_check = QCheckBox("Copy HKXs into Meshes")
        mesh_row.addWidget(self.meshes_edit, stretch=1)
        mesh_row.addWidget(self.choose_meshes_btn)
        mesh_row.addWidget(self.stage_check)
        root.addLayout(mesh_row)

        self.preview = QTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setMaximumHeight(150)
        root.addWidget(self.preview)

        action_row = QHBoxLayout()
        self.generate_btn = QPushButton("Generate / Update")
        self.close_btn = QPushButton("Close")
        action_row.addWidget(self.generate_btn)
        action_row.addWidget(self.close_btn)
        action_row.addStretch()
        root.addLayout(action_row)

        self.add_hkx_btn.clicked.connect(self._choose_hkx)
        self.clear_hkx_btn.clicked.connect(self.hkx_list.clear)
        self.choose_esp_btn.clicked.connect(self._choose_esp)
        self.choose_meshes_btn.clicked.connect(self._choose_meshes)
        self.create_radio.clicked.connect(lambda: self.update_radio.setChecked(False))
        self.update_radio.clicked.connect(lambda: self.create_radio.setChecked(False))
        self.generate_btn.clicked.connect(self._generate)
        self.close_btn.clicked.connect(self.close)
        self.hkx_list.itemChanged.connect(self._refresh_preview)
        self.esp_edit.textChanged.connect(self._refresh_preview)
        self.meshes_edit.textChanged.connect(self._refresh_preview)
        self.stage_check.toggled.connect(self._refresh_preview)

    def add_hkx(self, paths) -> None:
        for raw in paths:
            path = str(Path(raw).resolve())
            if self.hkx_list.findItems(path, __import__("PySide6.QtCore", fromlist=["Qt"]).Qt.MatchExactly) == []:
                self.hkx_list.addItem(path)
        self._refresh_preview()

    def _choose_hkx(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Choose Fallout 4 HKX animations", "", "HKX animations (*.hkx *.HKX)")
        if files:
            self.add_hkx(files)

    def _choose_esp(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Choose ESP path", self.esp_edit.text(), "Fallout 4 plugin (*.esp)")
        if path:
            self.esp_edit.setText(path)
            self.create_radio.setChecked(not Path(path).exists())
            self.update_radio.setChecked(Path(path).exists())

    def _choose_meshes(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose staging Meshes directory", self.meshes_edit.text())
        if folder:
            self.meshes_edit.setText(folder)

    def _refresh_preview(self, *_args) -> None:
        meshes = Path(self.meshes_edit.text()) if self.meshes_edit.text().strip() else None
        lines = []
        for i in range(self.hkx_list.count()):
            path = Path(self.hkx_list.item(i).text())
            gnam = infer_gnam(path, meshes, staged=self.stage_check.isChecked())
            lines.append(f"{path.name} -> {editor_id_for(path.name)} | {gnam or 'GNAM NOT INFERRED'}")
        self.preview.setPlainText("\n".join(lines) if lines else "Add HKX files to preview EditorIDs and GNAM paths.")

    def _plan(self) -> EspPlan:
        return EspPlan(
            hkx_files=[Path(self.hkx_list.item(i).text()) for i in range(self.hkx_list.count())],
            esp_path=Path(self.esp_edit.text()) if self.esp_edit.text().strip() else None,
            create_new=self.create_radio.isChecked(),
            esl_flag=self.esl_check.isChecked(),
            meshes_dir=Path(self.meshes_edit.text()) if self.meshes_edit.text().strip() else None,
            stage_hkx=self.stage_check.isChecked(),
        )

    def _generate(self) -> None:
        plan = self._plan()
        if not plan.hkx_files:
            QMessageBox.information(self, "Make ESP", "Add at least one HKX animation.")
            return
        if plan.esp_path is None:
            QMessageBox.information(self, "Make ESP", "Choose an ESP path.")
            return
        try:
            result: EspResult = build_esp(plan)
        except Exception as exc:
            self._log(f"Make ESP failed: {type(exc).__name__}: {exc}")
            QMessageBox.warning(self, "Make ESP", f"Could not generate plugin: {exc}")
            return
        self._log(f"Make ESP: success={result.success} created={len(result.created)} duplicates={len(result.skipped_duplicates)} collisions={len(result.collisions)}")
        summary = [
            f"Created IDLE records: {len(result.created)}",
            f"Skipped duplicate animations: {len(result.skipped_duplicates)}",
            f"EditorID collisions: {len(result.collisions)}",
            f"Backup: {result.backup_path or 'none'}",
            f"ESL flagged: {result.esl_flagged}",
        ]
        if result.warnings:
            summary.append("Warnings: " + "; ".join(result.warnings))
        if result.errors:
            summary.append("Errors: " + "; ".join(result.errors))
        self.preview.setPlainText("\n".join(summary))
        QMessageBox.information(self, "Make ESP result", "\n".join(summary))



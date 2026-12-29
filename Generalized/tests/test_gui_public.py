"""Offscreen Qt GUI smoke tests using public synthetic fixtures."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication, QPushButton
except ImportError:  # GUI dependency is optional for backend-only setups
    QApplication = None

from Generalized.tests._public import fixture


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class GuiPublicTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._cwd = Path.cwd()
        cls._tmp = tempfile.TemporaryDirectory(prefix="saff-gui-test-")
        os.chdir(cls._tmp.name)
        cls.app = QApplication.instance() or QApplication([])

    @classmethod
    def tearDownClass(cls):
        os.chdir(cls._cwd)
        cls._tmp.cleanup()

    def test_annotation_dialog_scan_preview_reset_cancel(self):
        from Generalized.gui.annotation_dialog import AnnotationDialog
        dialog = AnnotationDialog(initial_hkx=[str(fixture("le_anon97_rich"))])
        buttons = {b.text(): b for b in dialog.findChildren(QPushButton)}
        self.assertIn("Scan", buttons)
        self.assertIn("Preview", buttons)
        self.assertIn("Apply to new files", buttons)
        self.assertIn("Reset", buttons)
        self.assertIn("Cancel", buttons)
        buttons["Scan"].click()
        self.assertGreater(dialog.name_table.rowCount(), 0)
        dialog.find_edit.setText("Synthetic")
        dialog.replace_edit.setText("Generic")
        buttons["Preview"].click()
        self.assertIn("would change", dialog.preview.toPlainText())
        buttons["Reset"].click()
        self.assertEqual(dialog.find_edit.text(), "")
        buttons["Cancel"].click()

    def test_application_identity_does_not_append_title_suffix(self):
        from Generalized.gui.app import MainWindow, configure_application
        from Generalized.gui.branding import FULL_PRODUCT_NAME
        configure_application(self.app)
        self.assertEqual(self.app.applicationName(), "SAFF")
        self.assertEqual(self.app.applicationDisplayName(), "")
        log_path = Path(self._tmp.name) / "identity_logs" / "session.log"
        window = MainWindow(log_path=log_path)
        self.assertEqual(window.windowTitle(), FULL_PRODUCT_NAME)
        self.assertTrue(log_path.parent.is_dir())
        self.assertTrue(window.diagnostics_path.is_file())
        window.close()

    def test_main_window_title_branding_and_edit_annotations_button(self):
        from Generalized.gui.app import MainWindow
        from Generalized.gui.branding import FULL_PRODUCT_NAME, WINDOW_CREDIT
        window = MainWindow(log_path=Path(self._tmp.name) / "Logs" / "saff-session.log")
        self.assertEqual(window.windowTitle(), FULL_PRODUCT_NAME)
        self.assertEqual(window.credit_label.text(), WINDOW_CREDIT)
        self.assertFalse(window.windowIcon().isNull())
        self.assertEqual(window.log_path.parent.name, "Logs")
        self.assertTrue(window.log_path.is_file())
        self.assertTrue(window.diagnostics_path.is_file())
        labels = {b.text() for b in window.findChildren(QPushButton)}
        self.assertIn("Edit Annotations", labels)
        self.assertIn("About", labels)
        window.close()

    def test_default_logs_directory_is_created(self):
        from unittest.mock import patch
        from Generalized.gui import icons
        with tempfile.TemporaryDirectory(prefix="saff-default-logs-") as tmp:
            with patch.object(icons, "package_root", return_value=Path(tmp)):
                logs = icons.default_logs_dir()
                self.assertEqual(logs, Path(tmp) / "Logs")
                self.assertTrue(logs.is_dir())
                self.assertTrue(os.access(logs, os.W_OK))
        with tempfile.TemporaryDirectory(prefix="saff-default-logs-frozen-") as tmp:
            with patch.object(icons, "package_root", return_value=Path(tmp)):
                path = icons.doc_path("THIRD_PARTY_NOTICES.md")
                self.assertEqual(path.name, "THIRD_PARTY_NOTICES.md")

    def test_about_dialog_identity_links_illustration_and_close(self):
        from Generalized.gui.about_dialog import AboutDialog
        from Generalized.gui.branding import (
            ABOUT_CAPTION, ABOUT_EXPANSION, AUTHOR_CREDIT, VERSION,
            DOCUMENTATION_URL, GITHUB_REPOSITORY_URL, NEXUS_PROFILE_URL,
        )
        dialog = AboutDialog()
        info = dialog.qualification_info()
        self.assertEqual(info["window_title"], "About SAFF")
        self.assertFalse(info["icon_is_null"])
        self.assertEqual(info["name"], "SAFF")
        self.assertEqual(info["version"], f"Version {VERSION}")
        self.assertEqual(info["expansion"], ABOUT_EXPANSION)
        self.assertEqual(info["author"], AUTHOR_CREDIT)
        self.assertIn(ABOUT_CAPTION, info["caption"])
        self.assertIn("Free to use. Donations appreciated.", info["support"])
        self.assertIn("Donations are entirely optional", info["support"])
        self.assertFalse(info["illustration_null"])
        self.assertEqual(info["links"]["nexus"], NEXUS_PROFILE_URL)
        self.assertEqual(info["links"]["github"], GITHUB_REPOSITORY_URL)
        self.assertEqual(info["links"]["docs"], DOCUMENTATION_URL)
        self.assertTrue(info["has_close_button"])
        self.assertTrue(info["license_document_exists"])
        self.assertEqual(Path(info["license_document"]).name, "LICENSE")
        self.assertTrue(info["credits_document_exists"])
        from PySide6.QtWidgets import QDialog
        dialog.close_button.click()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)

    def test_application_icon_resources(self):
        from Generalized.gui.icons import app_icon, resource_path
        icon = app_icon()
        self.assertFalse(icon.isNull())
        self.assertIn((16, 16), [(s.width(), s.height()) for s in icon.availableSizes()])
        self.assertIn((256, 256), [(s.width(), s.height()) for s in icon.availableSizes()])
        self.assertTrue(resource_path("Generalized", "gui", "about_flower.png").is_file())
        self.assertTrue(resource_path("saff_icon_new.png").is_file())


if __name__ == "__main__":
    unittest.main()

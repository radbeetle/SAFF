"""Small About SAFF dialog with product identity, credits, links and support policy."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QFont, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from .branding import (
    ABOUT_CAPTION,
    ABOUT_EXPANSION,
    AUTHOR_CREDIT,
    APP_NAME,
    DOCUMENTATION_URL,
    FREE_SUPPORT_STATEMENT,
    GITHUB_REPOSITORY_URL,
    NEXUS_PROFILE_URL,
    VERSION,
)
from .icons import app_icon, doc_path, resource_path


def _link_button(text: str, url: str | None = None, local_file: str | None = None) -> QPushButton:
    button = QPushButton(text)
    button.setFlat(True)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setStyleSheet("QPushButton { text-decoration: underline; border: none; padding: 2px 3px; }")
    if url is not None:
        button.clicked.connect(lambda _checked=False, target=url: QDesktopServices.openUrl(QUrl(target)))
    elif local_file is not None:
        button.clicked.connect(lambda _checked=False, name=local_file: AboutDialog.open_local_doc(name))
    return button


class AboutDialog(QDialog):
    """Conventional About dialog; uses only PySide6 Widgets/Gui (no QtSvg)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"About {APP_NAME}")
        self.setWindowIcon(app_icon())
        self.setModal(True)
        self.setMinimumWidth(440)
        self.setSizeGripEnabled(False)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(16)
        illustration = QLabel()
        illustration.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        pixmap = QPixmap(str(resource_path("Generalized", "gui", "about_flower.png")))
        if not pixmap.isNull():
            target = 80
            scaled = pixmap.scaled(
                target * 2, target * 2,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            scaled.setDevicePixelRatio(2.0)
            illustration.setPixmap(scaled)
        illustration.setToolTip("Original saffron flower illustration created for SAFF with Linden")
        self.illustration_label = illustration
        header.addWidget(illustration, alignment=Qt.AlignmentFlag.AlignTop)

        identity = QVBoxLayout()
        identity.setSpacing(2)
        name_label = QLabel(APP_NAME)
        name_font = QFont(name_label.font())
        name_font.setPointSizeF(name_font.pointSizeF() * 1.8)
        name_font.setBold(True)
        name_label.setFont(name_font)
        version_label = QLabel(f"Version {VERSION}")
        expansion_label = QLabel(ABOUT_EXPANSION)
        author_label = QLabel(AUTHOR_CREDIT)
        identity.addWidget(name_label)
        identity.addWidget(version_label)
        identity.addWidget(expansion_label)
        identity.addWidget(author_label)
        identity.addStretch(1)
        self.name_label = name_label
        self.version_label = version_label
        self.expansion_label = expansion_label
        self.author_label = author_label
        header.addLayout(identity, stretch=1)
        root.addLayout(header)

        caption = QLabel(f"<i>{ABOUT_CAPTION}</i>")
        caption.setWordWrap(True)
        self.caption_label = caption
        root.addWidget(caption)

        links_row = QHBoxLayout()
        links_row.setSpacing(2)
        self.nexus_button = _link_button("Nexus Mods profile", url=NEXUS_PROFILE_URL)
        self.github_button = _link_button("GitHub repository", url=GITHUB_REPOSITORY_URL)
        self.docs_button = _link_button("Documentation", url=DOCUMENTATION_URL)
        self.license_button = _link_button("License", local_file="LICENSE")
        self.credits_button = _link_button("Third-party credits", local_file="THIRD_PARTY_NOTICES.md")
        for button in (
            self.nexus_button, self.github_button, self.docs_button,
            self.license_button, self.credits_button,
        ):
            links_row.addWidget(button)
        links_row.addStretch(1)
        self.links_row = links_row
        root.addLayout(links_row)

        support = QLabel(FREE_SUPPORT_STATEMENT)
        support.setWordWrap(True)
        self.support_label = support
        root.addWidget(support)

        root.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        self.close_button = buttons.button(QDialogButtonBox.StandardButton.Close)
        root.addWidget(buttons, alignment=Qt.AlignmentFlag.AlignRight)

    @staticmethod
    def open_local_doc(name: str) -> bool:
        """Open a bundled notice/document with the OS viewer; report if unavailable."""
        from PySide6.QtWidgets import QMessageBox

        path: Path = doc_path(name)
        if path.is_file() and QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve()))):
            return True
        detail = (
            "This document is bundled with the packaged SAFF release and is also "
            "available in the official SAFF source repository."
        )
        if name == "LICENSE" and not path.is_file():
            detail = (
                "SAFF is source-available. Its custom license text is available in "
                "the official SAFF source repository."
            )
        QMessageBox.information(None, APP_NAME, detail)
        return False

    def qualification_info(self) -> Dict[str, object]:
        """Structured, non-private state used by automated About-dialog checks."""
        license_path = doc_path("LICENSE")
        credits_path = doc_path("THIRD_PARTY_NOTICES.md")
        return {
            "window_title": self.windowTitle(),
            "icon_is_null": bool(self.windowIcon().isNull()),
            "name": self.name_label.text(),
            "version": self.version_label.text(),
            "expansion": self.expansion_label.text(),
            "author": self.author_label.text(),
            "caption": self.caption_label.text(),
            "support": self.support_label.text(),
            "illustration_null": bool(self.illustration_label.pixmap() is None or self.illustration_label.pixmap().isNull()),
            "links": {
                "nexus": NEXUS_PROFILE_URL,
                "github": GITHUB_REPOSITORY_URL,
                "docs": DOCUMENTATION_URL,
            },
            "license_document": str(license_path),
            "license_document_exists": bool(license_path.is_file()),
            "credits_document": str(credits_path),
            "credits_document_exists": bool(credits_path.is_file()),
            "has_close_button": self.close_button is not None,
            "minimum_width": self.minimumWidth(),
        }

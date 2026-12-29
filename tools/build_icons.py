"""Generate SAFF application icon resources and the About illustration PNG.

Run from the SAFF repository root:
    python -B tools/build_icons.py

Inputs:
    saff_icon_new.png          Owner-supplied recoloured saffron flower artwork
                               (preserved unmodified as the source of truth).
    assets/about_flower.svg    Original SAFF About illustration (Linden).

Outputs:
    saff-icon.ico              Multi-size Windows ICO (16..256) for the EXE,
                               main window, taskbar and dialogs.
    saff-icon.png              256x256 RGBA PNG for Qt icon loading.
    Generalized/gui/about_flower.png
                               Antialiased PNG rendered from the About SVG so
                               the packaged application needs no QtSvg module.

Uses only PySide6 (QtGui/QtSvg) and the Python standard library; no Pillow.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter, QPixmap

REPO = Path(__file__).resolve().parents[1]
SOURCE_ICON = REPO / "saff_icon_new.png"
ICON_ICO = REPO / "saff-icon.ico"
ICON_PNG = REPO / "saff-icon.png"
ABOUT_SVG = REPO / "assets" / "about_flower.svg"
ABOUT_PNG = REPO / "Generalized" / "gui" / "about_flower.png"
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)


def alpha_bbox(image: QImage) -> tuple[int, int, int, int]:
    image = image.convertToFormat(QImage.Format.Format_ARGB32)
    min_x, min_y, max_x, max_y = image.width(), image.height(), -1, -1
    for y in range(image.height()):
        for x in range(image.width()):
            if image.pixelColor(x, y).alpha() > 0:
                min_x = min(min_x, x)
                min_y = min(min_y, y)
                max_x = max(max_x, x)
                max_y = max(max_y, y)
    if max_x < 0:
        raise ValueError("source icon is fully transparent")
    return min_x, min_y, max_x, max_y


def scaled_argb32(image: QImage, size: int) -> QImage:
    scaled = image.scaled(size, size, Qt.AspectRatioMode.IgnoreAspectRatio,
                          Qt.TransformationMode.SmoothTransformation)
    return scaled.convertToFormat(QImage.Format.Format_ARGB32)


def dib_entry(image: QImage) -> bytes:
    """Build a 32-bit BGRA BMP (DIB) icon image with a legacy AND mask."""
    w, h = image.width(), image.height()
    stride = image.bytesPerLine()
    raw = bytes(image.constBits())
    xor = bytearray()
    mask_row_bytes = ((w + 31) // 32) * 4
    and_mask = bytearray(mask_row_bytes * h)
    for y in range(h - 1, -1, -1):
        row = raw[y * stride: y * stride + w * 4]
        for x in range(w):
            b, g, r, a = row[x * 4: x * 4 + 4]
            xor.extend((b, g, r, a))
            if a < 128:
                and_mask[(h - 1 - y) * mask_row_bytes + (x // 8)] |= 0x80 >> (x % 8)
    header = struct.pack(
        "<IiiHHIIiiII",
        40, w, h * 2, 1, 32, 0, len(xor) + len(and_mask), 0, 0, 0, 0,
    )
    return header + bytes(xor) + bytes(and_mask)


def write_ico(path: Path, source: QImage, sizes: tuple[int, ...]) -> None:
    entries = []
    images = []
    offset = 6 + 16 * len(sizes)
    for size in sizes:
        data = dib_entry(scaled_argb32(source, size))
        entries.append(struct.pack(
            "<BBBBHHII",
            size if size < 256 else 0,
            size if size < 256 else 0,
            0, 0, 1, 32, len(data), offset,
        ))
        images.append(data)
        offset += len(data)
    path.write_bytes(struct.pack("<HHH", 0, 1, len(sizes)) + b"".join(entries) + b"".join(images))


def render_about_flower(path: Path, size: int = 320) -> None:
    from PySide6.QtSvg import QSvgRenderer

    renderer = QSvgRenderer(str(ABOUT_SVG))
    if not renderer.isValid():
        raise ValueError(f"invalid About illustration: {ABOUT_SVG}")
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        renderer.render(painter)
    finally:
        painter.end()
    if not image.save(str(path)):
        raise OSError(f"failed to write {path}")


def main() -> int:
    if not SOURCE_ICON.is_file():
        print(f"ERROR: owner-supplied artwork not found: {SOURCE_ICON}", file=sys.stderr)
        return 2
    source = QImage(str(SOURCE_ICON)).convertToFormat(QImage.Format.Format_ARGB32)
    left, top, right, bottom = alpha_bbox(source)
    crop = source.copy(left, top, right - left + 1, bottom - top + 1)
    if crop.width() != crop.height():
        side = min(crop.width(), crop.height())
        crop = crop.copy((crop.width() - side) // 2, (crop.height() - side) // 2, side, side)
    write_ico(ICON_ICO, crop, ICO_SIZES)
    scaled_argb32(crop, 256).save(str(ICON_PNG))
    render_about_flower(ABOUT_PNG)
    print(f"icon source: {SOURCE_ICON.name} -> crop ({left},{top})-({right},{bottom}), {crop.width()}x{crop.height()}")
    print(f"wrote {ICON_ICO.name} ({ICON_ICO.stat().st_size} bytes), sizes: {ICO_SIZES}")
    print(f"wrote {ICON_PNG.name} ({ICON_PNG.stat().st_size} bytes), 256x256")
    print(f"wrote {ABOUT_PNG.relative_to(REPO)} ({ABOUT_PNG.stat().st_size} bytes), 320x320")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

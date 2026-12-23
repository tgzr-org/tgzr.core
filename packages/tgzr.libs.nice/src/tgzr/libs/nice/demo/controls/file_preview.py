"""Demo of tgzr.libs.nice.controls.file_preview."""

from __future__ import annotations

import base64
import struct
import urllib.parse
import zlib

from nicegui import ui
from tgzr.libs.nice.controls.file_preview import FilePreview, download_bytes, show_file_preview


def _png(width: int, height: int, cell: int = 16, transparent: bool = False) -> str:
    """A checkerboard PNG as a data URL (no image library needed); ``transparent``: the light
    squares are see-through."""
    light = b"\x00\x00\x00\x00" if transparent else b"\xf0\xf0\xf0\xff"
    rows = b"".join(
        b"\x00" + b"".join(b"\xe0\x50\x60\xff" if (x // cell + y // cell) % 2 else light for x in range(width))
        for y in range(height)
    )

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )
    return "data:image/png;base64," + base64.b64encode(png).decode()


SVG = "data:image/svg+xml," + urllib.parse.quote(
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 60" width="100" height="60">'
    '<rect width="100" height="60" rx="8" fill="#4C8DFF"/><circle cx="30" cy="30" r="18" fill="#FFE066"/>'
    '<text x="55" y="36" font-size="14" fill="white">SVG</text></svg>'
)
FILES = {
    "small.png (64 x 48: shown at its size)": (_png(64, 48, 8), "small.png", "image/png"),
    "large.png (2400 x 1600: shown smaller to fit)": (_png(2400, 1600, 100), "large.png", "image/png"),
    "holes.png (transparent squares: try the checkered background)": (
        _png(480, 320, 40, transparent=True),
        "holes.png",
        "image/png",
    ),
    "drawing.svg (fitted)": (SVG, "drawing.svg", "image/svg+xml"),
    "notes.txt (no preview)": ("data:text/plain,hello", "notes.txt", "text/plain"),
}


def demo() -> None:
    ui.label("As an element: drag to pan, the wheel zooms.")
    src, name, kind = FILES["large.png (2400 x 1600: shown smaller to fit)"]
    FilePreview(src, name=name, content_type=kind).classes("w-full h-80")
    ui.label(
        "Full window: Escape, the close button or a click beside the image closes it. Annotate, then Save annotated downloads the copy."
    )
    with ui.row():
        for label, (src, name, kind) in FILES.items():
            ui.button(
                label,
                on_click=lambda s=src, n=name, k=kind: show_file_preview(
                    s, name=n, content_type=k, on_save_annotated=download_bytes
                ),
            ).props("no-caps outline")

"""A file preview: a toolbar (name; a checkered background toggle, for images with transparent
parts; zoom out / reset / in, download, close) over the file.

Images pan (drag) and zoom (mouse wheel, around the pointer). A pixel image starts at
its own size, or smaller when it does not fit: it is never enlarged to fit. An SVG
starts fitted. A video plays with the browser's controls, at its own size or smaller to fit; a
card says so when the browser has no codec for it (the desktop's Qt WebEngine plays WebM and AV1,
not H.264). Other files show a card with their name and type, and can be downloaded.

Use it as an element anywhere, or full window with :func:`show_file_preview`, which
closes on Escape, on the close button, and on a click beside the image or video::

    from tgzr.libs.nice.controls.file_preview import FilePreview, show_file_preview

    FilePreview(url, name="plan.png", content_type="image/png").classes("w-full h-96")
    show_file_preview(url, name="plan.png", content_type="image/png")

``src`` is a URL the page can load, or a ``data:`` URL. Download goes through
NiceGUI's ``ui.download`` unless ``on_download`` says otherwise.

**Annotations:** with ``on_save_annotated``, an annotate toggle (next to the checkered
background one) shows pen, highlighter and eraser tools, a color, undo and clear, and Save
annotated. The browser draws the image with the strokes at the image's size and sends it through a hidden ``ui.upload`` (the live
connection refuses messages over 1 MB); ``on_save_annotated(data, content_type, name)``
then gets the bytes. Pass :func:`download_bytes` to download them. What the caller
does with them is its own business: the preview stays open, the strokes stay.
"""

from __future__ import annotations

import base64
import binascii
import inspect
import urllib.parse
from collections.abc import Callable
from typing import Any

from nicegui import ui
from tgzr.libs.nice.controls.blob_views import human_size

__all__ = ["FilePreview", "annotated_name", "download_bytes", "download_src", "show_file_preview"]

# What an annotated image is saved as: lossy stays lossy (a photo as PNG would grow a lot),
# everything else (PNG, GIF, SVG...) becomes PNG.
_ANNOTATED_TYPES = {"image/jpeg": ("image/jpeg", "jpg"), "image/webp": ("image/webp", "webp")}


def _data_url_bytes(src: str) -> tuple[bytes, str]:
    """(bytes, media type) of a ``data:`` URL."""
    head, _, payload = src.partition(",")
    meta = head.removeprefix("data:")
    media = meta.split(";", 1)[0]
    if meta.endswith(";base64"):
        try:
            return base64.b64decode(payload), media
        except binascii.Error as e:
            raise ValueError(f"not a base64 data URL: {e}") from e
    return urllib.parse.unquote_to_bytes(payload), media


def download_src(src: str, name: str = "", content_type: str = "") -> None:
    """Download what ``src`` points at (a ``data:`` URL or a URL of this page's server)
    as ``name``, with ``ui.download``."""
    if src.startswith("data:"):
        data, media = _data_url_bytes(src)
        ui.download.content(data, name or "file", content_type or media)
    else:
        ui.download(src, name or None, content_type)


def download_bytes(data: bytes, content_type: str, name: str) -> None:
    """Download bytes as ``name`` (an ``on_save_annotated`` that saves the annotated image)."""
    ui.download.content(data, name, content_type)


def annotated_name(name: str, content_type: str) -> tuple[str, str]:
    """(file name, content type) of the annotated copy of ``name``: ``plan.png`` gives
    ``plan-annotated.png``; a JPEG or WebP keeps its type, anything else becomes PNG."""
    kind, ext = _ANNOTATED_TYPES.get(content_type, ("image/png", "png"))
    stem = name.rsplit(".", 1)[0] if "." in name.strip(".") else name
    return f"{stem or 'image'}-annotated.{ext}", kind


async def _call(fn: Callable[..., Any], *args: Any) -> None:
    result = fn(*args)
    if inspect.isawaitable(result):
        await result


class FilePreview(ui.element, component="file_preview.js"):
    """A file with a toolbar; images pan and zoom, and can be annotated; videos play.

    :param src: a URL the page can load, or a ``data:`` URL
    :param name: shown in the toolbar, and the downloaded file's name
    :param content_type: ``image/...`` shows the image (``image/svg+xml`` is fitted),
        ``video/...`` plays the video; other types show a card. Serve a video's file with
        ``app.add_media_file``, so that it can be played before it is all there
    :param on_download: called by the Download button (default: :func:`download_src`)
    :param on_close: when given, a close button shows and a click beside the image calls it
        (after asking, when there are annotations)
    :param on_save_annotated: when given, the image can be annotated; Save annotated calls
        it with ``(data, content_type, name)`` (see :func:`annotated_name`)
    :param max_annotated_bytes: a larger annotated image is not sent: ``on_too_large(size)``
        is called instead (default: a notification)
    """

    def __init__(
        self,
        src: str,
        *,
        name: str = "",
        content_type: str = "",
        on_download: Callable[[], Any] | None = None,
        on_close: Callable[[], Any] | None = None,
        on_save_annotated: Callable[[bytes, str, str], Any] | None = None,
        max_annotated_bytes: int | None = None,
        on_too_large: Callable[[int], Any] | None = None,
    ) -> None:
        super().__init__()
        self._props["src"] = src
        self._props["name"] = name
        self._props["content-type"] = content_type
        self._props["closable"] = on_close is not None
        self.on("download", lambda: (on_download or (lambda: download_src(src, name, content_type)))())
        if on_close is not None:
            self.on("close", lambda: on_close())
        self.on_save_annotated = on_save_annotated
        self.max_annotated_bytes = max_annotated_bytes
        self._on_too_large = on_too_large
        if on_save_annotated is not None:
            saved_name, saved_type = annotated_name(name, content_type)
            self._props["annotated-name"] = saved_name
            self._props["annotated-type"] = saved_type
            self._props["max-annotated-bytes"] = max_annotated_bytes
            with self:  # hidden: the browser feeds it the annotated image
                self.uploader = ui.upload(auto_upload=True, on_upload=self._uploaded).mark("file-preview-upload")
            self._props["uploader-id"] = self.uploader.id
            self.on("too_large", lambda e: self._too_large(int(e.args)))
            self.on("save_failed", lambda e: ui.notify(f"The annotated image was not made: {e.args}", type="negative"))

    async def _uploaded(self, e: Any) -> None:
        self.uploader.reset()
        if self.on_save_annotated is None:
            return
        data = await e.file.read()
        await _call(self.on_save_annotated, data, e.file.content_type or "", e.file.name or "")

    def _too_large(self, size: int) -> None:
        if self._on_too_large is not None:
            self._on_too_large(size)
            return
        limit = human_size(self.max_annotated_bytes) if self.max_annotated_bytes else "the limit"
        ui.notify(f"The annotated image is {human_size(size)}: larger than {limit}", type="warning")

    def zoom_in(self) -> None:
        self.run_method("zoomIn")

    def zoom_out(self) -> None:
        self.run_method("zoomOut")

    def zoom_reset(self) -> None:
        self.run_method("reset")


def show_file_preview(
    src: str,
    *,
    name: str = "",
    content_type: str = "",
    on_download: Callable[[], Any] | None = None,
    on_save_annotated: Callable[[bytes, str, str], Any] | None = None,
    max_annotated_bytes: int | None = None,
    on_too_large: Callable[[int], Any] | None = None,
) -> ui.dialog:
    """Show a file full window; Escape, the close button or a click beside the image
    or video closes it (and deletes it). Close it yourself with the dialog returned."""
    # Escape is the preview's own (it asks first when there are annotations).
    with ui.dialog().props("maximized no-esc-dismiss transition-show=fade transition-hide=fade") as dialog:
        FilePreview(
            src,
            name=name,
            content_type=content_type,
            on_download=on_download,
            on_close=dialog.close,
            on_save_annotated=on_save_annotated,
            max_annotated_bytes=max_annotated_bytes,
            on_too_large=on_too_large,
        ).classes("w-full h-full").mark("file-preview")
    dialog.on("hide", dialog.delete)
    dialog.open()
    return dialog

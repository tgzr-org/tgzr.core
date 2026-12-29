## A file with a toolbar

`FilePreview` shows a file under a toolbar: its name, a **checkered background** toggle in the
middle (images: shows their transparent parts), **zoom out / reset / zoom in** (images),
**download**, and **close** when it can close.

- **Images** pan with a drag and zoom with the mouse wheel, around the pointer.
- A **pixel image** (PNG, JPEG, GIF, WebP) starts at its own size, or smaller when it does not
  fit: it is never enlarged to fit. **Reset** goes back to that size.
- An **SVG** (`image/svg+xml`) starts fitted to the view, larger or smaller.
- A **video** (`video/...`) plays with the browser's own controls, at its own size or smaller to fit. When
  the browser has no codec for it, a card says so and the file can be downloaded. The tgzr desktop (Qt
  WebEngine) plays WebM and AV1, not H.264.
- **Other files** show a card with their name and type; they can still be downloaded.

```python
from tgzr.libs.nice.controls.file_preview import FilePreview, show_file_preview

FilePreview(url, name="plan.png", content_type="image/png").classes("w-full h-96")  # an element
show_file_preview(url, name="plan.png", content_type="image/png")  # full window
```

`show_file_preview` opens a full-window dialog. **Escape**, the **close** button, or a **click
beside the image or video** (not a drag) closes it.

### Annotations

Pass `on_save_annotated` to let people draw on an image: an **annotate** toggle (a pen icon, in the
middle next to the checkered background toggle) shows a second row
with a **pen**, a **highlighter** (wide and see-through; overlapping highlights do not darken), an
**eraser** (removes the strokes its circle touches),
six colors and a full color picker, **undo** (Ctrl+Z: also undoes an erase or a clear), **clear** and **Save annotated**. While
annotating, a drag draws; the middle button or Space + drag pans; the wheel still zooms. Closing
or leaving annotate mode with strokes asks first (Discard / Keep annotating).

```python
from tgzr.libs.nice.controls.file_preview import download_bytes, show_file_preview

show_file_preview(url, name="plan.png", content_type="image/png", on_save_annotated=download_bytes)


async def post_it(data: bytes, content_type: str, name: str) -> None:
    """Your app's: upload it, attach it to something..."""


show_file_preview(
    url, name="plan.png", content_type="image/png", on_save_annotated=post_it, max_annotated_bytes=5 * 1024 * 1024
)
```

The browser draws the image and the strokes at the image's own size (an SVG at least 1024 px
wide). A JPEG or WebP stays JPEG or WebP; anything else becomes PNG; the name is
`<name>-annotated.<ext>` (`annotated_name`). The bytes come back through a hidden `ui.upload`,
since NiceGUI's live connection refuses messages over 1 MB. A copy larger than
`max_annotated_bytes` is not sent: `on_too_large(size)` runs, or a notification says so. The
preview stays open and keeps the strokes: close it with the dialog `show_file_preview` returns.
Only images the page can read can be annotated (a `data:` URL, the page's own server, or CORS).

`src` is a URL the page can load, or a `data:` URL. **Download** calls NiceGUI's `ui.download`
(a `data:` URL is sent as its bytes) unless you pass `on_download`. In the desktop, the shell
asks where to save the file.

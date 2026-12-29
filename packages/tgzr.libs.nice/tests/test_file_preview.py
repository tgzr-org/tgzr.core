"""FilePreview: its props, download (data: URLs as bytes), closing the full-window view, and
annotations reaching Python. Pan, zoom and drawing run in the browser (file_preview.js):
checked with screenshots and by decoding a saved image."""

from __future__ import annotations

import asyncio

from nicegui import ui
from nicegui.elements.upload_files import SmallFileUpload
from tgzr.libs.nice.controls import file_preview
from tgzr.libs.nice.controls.file_preview import FilePreview, annotated_name, download_src, show_file_preview

PNG = "data:image/png;base64,iVBORw0KGgo="


def test_download_sends_a_data_url_as_its_bytes(monkeypatch):
    sent: list = []
    monkeypatch.setattr(ui.download, "content", lambda *a: sent.append(("content", *a)))
    monkeypatch.setattr(file_preview.ui, "download", ui.download)
    download_src(PNG, "a.png")
    download_src("data:text/plain,hello%20you", "n.txt", "text/plain")
    assert sent == [
        ("content", b"\x89PNG\r\n\x1a\n", "a.png", "image/png"),
        ("content", b"hello you", "n.txt", "text/plain"),
    ]


async def test_the_element_carries_the_file_and_asks_python_to_download(simulate):
    made: dict = {}
    asked: list[str] = []

    def root():
        made["fp"] = FilePreview(PNG, name="a.png", content_type="image/png", on_download=lambda: asked.append("dl"))
        made["fp"].mark("fp")

    async with simulate(root) as user:
        await user.open("/")
        fp: FilePreview = made["fp"]
        assert (fp.props["src"], fp.props["name"], fp.props["content-type"]) == (PNG, "a.png", "image/png")
        assert fp.props["closable"] is False  # no on_close: no close button
        user.find(marker="fp").trigger("download")
        assert asked == ["dl"]


async def test_a_video_is_passed_with_its_type_and_is_never_annotated_by_default(simulate):
    made: dict = {}

    def root():
        made["fp"] = FilePreview("/media/sh010.webm", name="sh010.webm", content_type="video/webm")

    async with simulate(root) as user:
        await user.open("/")
        fp: FilePreview = made["fp"]
        assert (fp.props["src"], fp.props["content-type"]) == ("/media/sh010.webm", "video/webm")
        assert "annotated-name" not in fp.props


async def test_show_file_preview_opens_full_window_and_closes(simulate):
    made: dict = {}

    def root():
        ui.button(
            "open", on_click=lambda: made.update(d=show_file_preview(PNG, name="a.png", content_type="image/png"))
        )

    async with simulate(root) as user:
        await user.open("/")
        user.find("open").click()
        await user.should_see(marker="file-preview")
        [fp] = user.find(marker="file-preview").elements
        assert fp.props["closable"] is True
        assert made["d"].value is True and "maximized" in made["d"].props
        user.find(marker="file-preview").trigger("close")  # the X, Escape or a click beside the image
        assert made["d"].value is False  # the browser's hide event then deletes it


def test_annotated_name_keeps_lossy_types_and_makes_the_rest_png():
    assert annotated_name("plan.png", "image/png") == ("plan-annotated.png", "image/png")
    assert annotated_name("photo.JPG", "image/jpeg") == ("photo-annotated.jpg", "image/jpeg")
    assert annotated_name("shot.webp", "image/webp") == ("shot-annotated.webp", "image/webp")
    assert annotated_name("logo.svg", "image/svg+xml") == ("logo-annotated.png", "image/png")
    assert annotated_name("anim.gif", "image/gif") == ("anim-annotated.png", "image/png")
    assert annotated_name("", "image/png") == ("image-annotated.png", "image/png")
    assert annotated_name(".hidden", "image/png") == (".hidden-annotated.png", "image/png")


async def test_annotate_needs_a_save_callback_and_the_upload_reaches_it(simulate):
    made: dict = {}
    saved: list = []
    too_large: list[int] = []

    async def keep(data: bytes, kind: str, name: str) -> None:
        saved.append((data, kind, name))

    def root():
        made["plain"] = FilePreview(PNG, name="a.png", content_type="image/png")
        made["fp"] = FilePreview(
            PNG,
            name="a.png",
            content_type="image/png",
            on_save_annotated=keep,
            max_annotated_bytes=1000,
            on_too_large=too_large.append,
        )

    async with simulate(root) as user:
        await user.open("/")
        plain, fp = made["plain"], made["fp"]
        assert "annotated-name" not in plain.props and not list(plain)  # no Annotate, no uploader
        assert (fp.props["annotated-name"], fp.props["annotated-type"]) == ("a-annotated.png", "image/png")
        assert fp.props["max-annotated-bytes"] == 1000
        assert fp.props["uploader-id"] == fp.uploader.id and fp.uploader in list(fp)
        # what the browser does on Save annotated: feed the hidden upload
        await fp.uploader.handle_uploads([SmallFileUpload("a-annotated.png", "image/png", b"\x89PNG...")])
        for _ in range(100):  # the upload handler runs as a task
            if saved:
                break
            await asyncio.sleep(0.01)
        assert saved == [(b"\x89PNG...", "image/png", "a-annotated.png")]
        fp._too_large(4096)  # the browser's too_large event
        assert too_large == [4096]

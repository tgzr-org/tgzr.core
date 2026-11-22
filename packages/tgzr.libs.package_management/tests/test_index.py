"""Reading package indexes (PEP 691 JSON, PEP 503 HTML)."""

from __future__ import annotations

import httpx
import pytest
from tgzr.libs.package_management.index import IndexUnavailable, index_versions, latest_version

INDEX = "https://pkgs.example/simple"


def _files(*names: str, yanked: tuple[str, ...] = ()) -> list[dict]:
    return [{"filename": n, "yanked": n in yanked} for n in names]


def _json_index(files: list[dict], calls: list[str] | None = None) -> httpx.Client:
    def handler(req: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(str(req.url))
        if req.url.path != "/simple/acme-notes/":
            return httpx.Response(404)
        return httpx.Response(
            200,
            json={"meta": {"api-version": "1.1"}, "name": "acme-notes", "files": files},
            headers={"content-type": "application/vnd.pypi.simple.v1+json"},
        )

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_latest_ignores_yanked_and_prereleases():
    http = _json_index(
        _files(
            "acme_notes-1.0.0-py3-none-any.whl",
            "acme_notes-1.2.0.tar.gz",
            "acme_notes-1.3.0-py3-none-any.whl",
            "acme_notes-2.0.0rc1-py3-none-any.whl",
            yanked=("acme_notes-1.3.0-py3-none-any.whl",),
        )
    )
    assert latest_version(INDEX, "acme.notes", http) == "1.2.0"
    assert latest_version(INDEX, "acme.notes", http, pre=True) == "2.0.0rc1"


def test_html_index():
    page = (
        '<html><body><a href="../../f/acme_notes-1.0.0.tar.gz#sha256=x">acme_notes-1.0.0.tar.gz</a>'
        '<a href="x" data-yanked="">acme_notes-1.5.0.tar.gz</a>'
        '<a href="y">acme_notes-1.1.0-py3-none-any.whl</a></body></html>'
    )
    http = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, text=page, headers={"content-type": "text/html"}))
    )
    assert latest_version(INDEX, "acme-notes", http) == "1.1.0"


def test_unknown_package_and_unreachable_index():
    with pytest.raises(IndexUnavailable, match="is not on"):
        latest_version(INDEX, "other", _json_index([]))

    def boom(_req):
        raise httpx.ConnectError("no route")

    with pytest.raises(IndexUnavailable, match="no route"):
        latest_version(INDEX, "acme.notes", httpx.Client(transport=httpx.MockTransport(boom)))


def test_index_versions_lists_every_file():
    http = _json_index(_files("acme_notes-1.0.0.tar.gz", "acme_notes-1.0.0-py3-none-any.whl", "README.txt"))
    assert [(str(v), y) for v, y in index_versions(INDEX, "acme-notes", http)] == [("1.0.0", False), ("1.0.0", False)]


def test_a_devpi_stage_without_simple():
    """uv takes ``https://host/user/stage``; devpi serves the pages under ``+simple``."""

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path != "/acme/beta/+simple/acme-notes/":
            return httpx.Response(404)
        return httpx.Response(
            200,
            json={"files": _files("acme_notes-1.0-py3-none-any.whl")},
            headers={"content-type": "application/vnd.pypi.simple.v1+json"},
        )

    http = httpx.Client(transport=httpx.MockTransport(handler))
    assert latest_version("https://pi.test/acme/beta", "acme.notes", http) == "1.0"
    with pytest.raises(IndexUnavailable, match="is not on"):
        latest_version("https://pi.test/acme/beta", "other", http)

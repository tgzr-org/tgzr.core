"""Reading package indexes through the simple repository API.

JSON (PEP 691) when the index offers it, else the HTML page (PEP 503).
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from urllib.parse import urljoin

import httpx
from packaging.utils import (
    InvalidSdistFilename,
    InvalidWheelFilename,
    canonicalize_name,
    parse_sdist_filename,
    parse_wheel_filename,
)
from packaging.version import InvalidVersion, Version

JSON_ACCEPT = "application/vnd.pypi.simple.v1+json, text/html;q=0.1"
_ANCHOR = re.compile(r"<a\s([^>]*)>([^<]+)</a>", re.IGNORECASE)
_HREF = re.compile(r'href\s*=\s*"([^"]*)"', re.IGNORECASE)


class IndexUnavailable(Exception):
    pass


def _version_of(filename: str) -> Version | None:
    try:
        if filename.endswith(".whl"):
            return parse_wheel_filename(filename)[1]
        return parse_sdist_filename(filename)[1]
    except (InvalidWheelFilename, InvalidSdistFilename, InvalidVersion):
        return None


@dataclass(frozen=True)
class IndexFile:
    """One file of a project on an index."""

    filename: str
    url: str  # absolute, without the hash fragment
    sha256: str  # "" when the index gives no hash
    yanked: bool
    version: Version | None  # None: not a wheel or sdist name we can parse

    @property
    def is_wheel(self) -> bool:
        return self.filename.endswith(".whl")


def _get_page(url: str, http: httpx.Client) -> httpx.Response:
    try:
        return http.get(url, headers={"Accept": JSON_ACCEPT}, follow_redirects=True)
    except httpx.HTTPError as e:
        raise IndexUnavailable(f"{url}: {e}") from e


def index_files(index_url: str, name: str, http: httpx.Client) -> list[IndexFile]:
    """Every file the index lists for ``name``. A devpi stage given without
    ``+simple`` (as uv accepts it) serves its project pages only under
    ``+simple``: that is tried when the plain URL is not found."""
    base = index_url.rstrip("/")
    url = f"{base}/{canonicalize_name(name)}/"
    r = _get_page(url, http)
    if r.status_code == 404 and not base.endswith("/+simple"):
        r = _get_page(f"{base}/+simple/{canonicalize_name(name)}/", http)
    if r.status_code == 404:
        raise IndexUnavailable(f"{name} is not on {index_url}")
    if r.is_error:
        raise IndexUnavailable(f"{url}: HTTP {r.status_code}")
    base = str(r.url)
    out: list[IndexFile] = []
    if "json" in r.headers.get("content-type", ""):
        for f in r.json().get("files", []):
            fname = f.get("filename", "")
            href, _, fragment = urljoin(base, f.get("url", "")).partition("#")
            sha = (f.get("hashes") or {}).get("sha256", "")
            if not sha and fragment.startswith("sha256="):
                sha = fragment[len("sha256=") :]
            out.append(IndexFile(fname, href, sha, bool(f.get("yanked")), _version_of(fname)))
    else:
        for attrs, text in _ANCHOR.findall(r.text):
            fname = html.unescape(text.strip())
            m = _HREF.search(attrs)
            href, _, fragment = urljoin(base, html.unescape(m.group(1)) if m else "").partition("#")
            sha = fragment[len("sha256=") :] if fragment.startswith("sha256=") else ""
            out.append(IndexFile(fname, href, sha, "data-yanked" in attrs, _version_of(fname)))
    return out


def index_versions(index_url: str, name: str, http: httpx.Client) -> list[tuple[Version, bool]]:
    """Every (version, yanked) the index lists for ``name``, one per file."""
    return [(f.version, f.yanked) for f in index_files(index_url, name, http) if f.version is not None]


def latest_version(index_url: str, name: str, http: httpx.Client, *, pre: bool = False) -> str | None:
    """The highest version on the index, ignoring yanked files and, unless
    ``pre``, pre-releases."""
    usable = [v for v, yanked in index_versions(index_url, name, http) if not yanked and (pre or not v.is_prerelease)]
    return str(max(usable)) if usable else None

"""Slugs, the home dir location and the ``.env`` lookup (no I/O beyond reading)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.parse
from pathlib import Path

from packaging.utils import canonicalize_name

HOME_FILE = "tgzr_home.json"
ENV_FILE = ".env"

# The variables the launcher sets for the client, and the client for plugin subprocesses.
ENV_HOME = "TGZR_HOME"
ENV_ORG = "TGZR_ORG"
ENV_CLIENT = "TGZR_CLIENT"
ENV_LAUNCHER = "TGZR_LAUNCHER"


def normalize_url(url: str) -> str:
    """An org URL as the edge stores it: scheme and host, no trailing slash."""
    url = url.strip().rstrip("/")
    if not url.startswith(("http://", "https://")):
        raise ValueError("the org URL must start with http:// or https://")
    if not urllib.parse.urlsplit(url).hostname:
        raise ValueError(f"no host in the org URL {url!r}")
    return url


def org_slug(url: str) -> str:
    """A short, file-system safe and stable name for an org's folder: its
    host (and port), plus a hash of the whole normalized URL."""
    url = normalize_url(url)
    parts = urllib.parse.urlsplit(url)
    readable = re.sub(r"[^a-z0-9.-]+", "-", (parts.netloc or "org").lower()).strip("-.")[:40] or "org"
    digest = hashlib.sha256(url.encode()).hexdigest()[:8]
    return f"{readable}-{digest}"


def client_slug(dist: str) -> str:
    """A client's folder name: its distribution name normalized like
    PEP 503 (lower case, runs of separators collapsed) but keeping the dots,
    and with ``-`` written ``_`` so the slug reads like the import path:
    ``Tgzr.Edge.Nice-Client`` and ``tgzr.edge.nice_client`` both give
    ``tgzr.edge.nice_client``."""
    dist = dist.strip()
    if not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?", dist):
        raise ValueError(f"not a distribution name: {dist!r}")
    parts = [canonicalize_name(p).replace("-", "_") for p in re.split(r"\.+", dist)]
    return ".".join(parts)


def default_home_dir() -> Path:
    return Path.home() / "tgzr_home"


def home_dir_from(flag: str | os.PathLike[str] | None) -> Path:
    """The home dir: ``flag`` > ``TGZR_HOME`` > :func:`default_home_dir`.
    Never read from a ``.env`` file."""
    if flag:
        return Path(flag).expanduser().absolute()
    env = os.environ.get(ENV_HOME)
    if env:
        return Path(env).expanduser().absolute()
    return default_home_dir()


def is_home(path: Path) -> bool:
    return (Path(path) / HOME_FILE).is_file()


def find_home(start: Path) -> Path | None:
    """The closest folder at or above ``start`` that is a tgzr home."""
    start = Path(start).absolute()
    for p in (start, *start.parents):
        if is_home(p):
            return p
    return None


def closest_env_file(focus: Path, home: Path | None = None) -> Path | None:
    """The first ``.env`` found walking up from ``focus`` to ``home``
    (inclusive). ``home`` defaults to :func:`find_home` of ``focus``; when
    ``focus`` is not inside a home, only ``focus`` itself is looked at.
    Only the closest file counts: files are never merged. The process's
    working directory plays no part."""
    focus = Path(focus).absolute()
    home = Path(home).absolute() if home is not None else find_home(focus)
    if home is not None and focus != home and home not in focus.parents:
        raise ValueError(f"{focus} is not inside the home {home}")
    for p in (focus, *focus.parents):
        candidate = p / ENV_FILE
        if candidate.is_file():
            return candidate
        if home is None or p == home:
            break
    return None


def parse_launcher_command(value: str) -> list[str]:
    """``TGZR_LAUNCHER`` holds a JSON list of arguments
    (``["/path/python", "-m", "tgzr.edge.launcher"]``) or one executable path."""
    value = value.strip()
    if value.startswith("["):
        try:
            cmd = json.loads(value)
        except ValueError as e:
            raise ValueError(f"{ENV_LAUNCHER} is not a valid JSON list: {e}") from e
        if not isinstance(cmd, list) or not cmd or not all(isinstance(a, str) for a in cmd):
            raise ValueError(f"{ENV_LAUNCHER} must be a non-empty JSON list of strings")
        return cmd
    if not value:
        raise ValueError(f"{ENV_LAUNCHER} is empty")
    return [value]

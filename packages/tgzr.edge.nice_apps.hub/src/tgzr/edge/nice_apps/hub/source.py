"""Where the hub's products come from (D70).

:class:`HubSource` is what the pages read. :class:`IndexSource`, the only
one today, crawls the package indexes the client installs from into a disk
catalog (``tgzr.libs.package_management.catalog``), in a background thread,
at most every :data:`REFRESH_EVERY` seconds. The cached catalog is shown at
once, and offline. Stars, reviews or trust levels would be another source
merged here, without changing the pages.
"""

from __future__ import annotations

import logging
import re
import threading
from abc import ABC, abstractmethod
from collections.abc import Callable
from importlib.metadata import distributions
from pathlib import Path

import httpx
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version
from tgzr.libs.package_management.catalog import INSTALLABLE_KINDS, KIND_GROUPS, TOPICS, Catalog, CatalogEntry

log = logging.getLogger("tgzr.edge.nice_apps.hub")

__all__ = ["REFRESH_EVERY", "HubSource", "IndexSource", "is_newer", "search"]

REFRESH_EVERY = 15 * 60.0  # seconds


class HubSource(ABC):
    """The products the hub shows. ``version`` moves on every change."""

    version: int = 0

    @abstractmethod
    def entries(self) -> list[CatalogEntry]:
        """The products of every index, by title."""

    def entry(self, name: str) -> CatalogEntry | None:
        name = canonicalize_name(name)
        return next((e for e in self.entries() if e.name == name), None)

    @abstractmethod
    def installed(self) -> list[CatalogEntry]:
        """The products installed in this client, as they describe themselves."""

    @abstractmethod
    def asset(self, path: str | None) -> Path | None:
        """The file of an entry's icon or screenshot."""

    @abstractmethod
    def refresh(self, *, force: bool = False) -> None:
        """Read the indexes again in the background (unless done recently)."""

    @property
    @abstractmethod
    def refreshing(self) -> bool: ...

    @property
    @abstractmethod
    def errors(self) -> dict[str, str]:
        """Index URL -> why it could not be read the last time."""

    @property
    def unavailable(self) -> str:
        """Why there are no indexes to read, as a sentence ("" when there are)."""
        return ""

    def clear_cache(self) -> str:
        """Forget what was read and read the indexes again. Returns why it cannot
        now, as a sentence ("" when done)."""
        return "This catalog has no cache."


class IndexSource(HubSource):
    """The products of the client's package indexes (``indexes()``, in
    priority order), cached under ``folder``.

    ``load`` asks for the indexes while there are none (blocking, in the
    background thread): it returns why there are none, as a sentence. The
    client only knows them once it has asked the org."""

    def __init__(
        self,
        folder: Path,
        indexes: Callable[[], tuple[str, ...]],
        *,
        http_factory: Callable[[], httpx.Client] | None = None,
        refresh_every: float = REFRESH_EVERY,
        load: Callable[[], str] | None = None,
    ) -> None:
        self.catalog = Catalog(folder)
        self.indexes = indexes
        self.load = load
        self._unavailable = ""
        self.http_factory = http_factory or (lambda: httpx.Client(timeout=30.0, follow_redirects=True))
        self.refresh_every = refresh_every
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._installed: list[CatalogEntry] | None = None
        self._bump = 0

    @property
    def version(self) -> int:  # type: ignore[override]
        return self.catalog.version + self._bump

    def entries(self) -> list[CatalogEntry]:
        return self.catalog.entries(self.indexes())

    def installed(self) -> list[CatalogEntry]:
        if self._installed is None:
            found = []
            for dist in distributions():
                groups = {ep.group for ep in dist.entry_points}
                if any(KIND_GROUPS.get(g) in INSTALLABLE_KINDS for g in groups):
                    try:
                        entry = self.catalog.installed_entry(dist)
                        if entry.installable:  # a library's service package is not an extension (V3-D59)
                            found.append(entry)
                    except Exception as e:  # noqa: BLE001 - one bad distribution never hides the others
                        log.info("cannot read %s: %s", dist.metadata.get("Name"), e)
            self._installed = sorted(found, key=lambda e: e.title.lower())
        return self._installed

    def asset(self, path: str | None) -> Path | None:
        return self.catalog.asset(path)

    @property
    def refreshing(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def errors(self) -> dict[str, str]:
        out = {}
        for url in self.indexes():
            status = self.catalog.status(url)
            if status is not None and status.error:
                out[url] = status.error
        return out

    @property
    def unavailable(self) -> str:
        return "" if self.indexes() else self._unavailable

    def clear_cache(self) -> str:
        with self._lock:
            if self.refreshing:
                return "The hub is reading the package indexes: try again in a moment."
            self.catalog.clear()
            self._installed = None
            self._bump += 1
        self.refresh(force=True)
        return ""

    def refresh(self, *, force: bool = False) -> None:
        with self._lock:
            if self.refreshing:
                return
            urls = self.indexes()
            if not urls:
                if self.load is None:
                    return
                target, args = self._load, ()
            else:
                stale = [u for u in urls if force or self.catalog.is_stale(u, self.refresh_every)]
                if not stale:
                    return
                target, args = self._refresh, (stale,)
            self._thread = threading.Thread(target=target, args=args, name="tgzr-hub-refresh", daemon=True)
            self._thread.start()
            self._bump += 1  # pages show "updating"

    def _load(self) -> None:
        assert self.load is not None
        try:
            self._unavailable = self.load()
        except Exception as e:  # noqa: BLE001 - shown on the page
            log.exception("hub: cannot get the package indexes")
            self._unavailable = f"The apps could not be listed: {e}"
        urls = self.indexes()
        if urls:
            self._unavailable = ""
            self._refresh([u for u in urls if self.catalog.is_stale(u, self.refresh_every)])
        else:
            self._bump += 1

    def _refresh(self, urls: list[str]) -> None:
        try:
            with self.http_factory() as http:
                for url in urls:
                    report = self.catalog.refresh(url, http)
                    if report.error or report.problems:
                        log.info("hub catalog of %s: %s %s", url, report.error, report.problems)
        except Exception:  # noqa: BLE001 - shown as "could not be read"
            log.exception("hub catalog refresh failed")
        finally:
            self._bump += 1


def is_newer(available: str, installed: str | None) -> bool:
    if not installed:
        return False
    try:
        return Version(available) > Version(installed)
    except InvalidVersion:
        return False


def search(entries: list[CatalogEntry], text: str) -> list[CatalogEntry]:
    """The entries matching every word of ``text``, best first: a word in the
    title counts most, then the tagline, tags, topics and publisher, then
    the description."""
    words = [w for w in re.split(r"\s+", text.lower().strip()) if w]
    if not words:
        return list(entries)
    scored = []
    for e in entries:
        fields = (
            (e.title.lower(), 8),
            (e.tagline.lower(), 4),
            (" ".join([*e.keywords, *(TOPICS.get(t, t) for t in e.topics), e.publisher]).lower(), 3),
            (e.distribution.lower(), 2),
            (e.description.lower(), 1),
        )
        score = 0
        for w in words:
            hit = sum(weight for text_, weight in fields if w in text_)
            if not hit:
                break
            score += hit
        else:
            scored.append((score, e))
    return [e for _, e in sorted(scored, key=lambda s: (-s[0], s[1].title.lower()))]

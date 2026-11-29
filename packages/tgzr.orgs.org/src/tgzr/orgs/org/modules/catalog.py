"""Which installed modules have a newer version on their index (D47).

A module installed from a registry is checked against the index it was
resolved from (its ``uv.lock`` source, D22), else its publisher's index
(``trusted_publishers``). The index is read with
:mod:`tgzr.libs.package_management.index` (D48). Yanked files and pre-releases are ignored, unless the installed version is
itself a pre-release.
"""

from __future__ import annotations

import threading
import time
from dataclasses import asdict, dataclass
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as dist_version
from typing import Any

import httpx
from packaging.version import InvalidVersion, Version
from tgzr.libs.package_management.index import IndexUnavailable, index_versions, latest_version
from tgzr.orgs.org.modules.loader import ModuleRegistry
from tgzr.orgs.org.settings import OrgSettings

__all__ = ["IndexUnavailable", "UpdateChecker", "UpdateInfo", "index_versions", "latest_version"]


@dataclass(frozen=True)
class UpdateInfo:
    namespace: str
    distribution: str | None
    installed: str | None
    latest: str | None = None
    index: str | None = None
    error: str | None = None  # why it could not be checked

    @property
    def available(self) -> bool:
        if not (self.installed and self.latest):
            return False
        try:
            return Version(self.latest) > Version(self.installed)
        except InvalidVersion:
            return False

    def as_dict(self) -> dict[str, Any]:
        return asdict(self) | {"update_available": self.available}


def _index_of(source: str, publisher: str, settings: OrgSettings) -> str | None:
    if source.startswith("registry:"):
        return source.removeprefix("registry:")
    if source.startswith("local:"):
        return None
    indexes = settings.publisher_indexes(publisher)
    return indexes[0] if indexes else None


class UpdateChecker:
    """Cached for ``ttl`` seconds: the admin UI may ask on every page load."""

    def __init__(self, settings: OrgSettings, *, ttl: float = 300.0, http: httpx.Client | None = None):
        self.settings = settings
        self.ttl = ttl
        self._http = http
        self._cache: tuple[float, list[UpdateInfo]] | None = None
        self._lock = threading.Lock()

    def check(self, registry: ModuleRegistry, *, refresh: bool = False) -> list[UpdateInfo]:
        with self._lock:
            if not refresh and self._cache and time.monotonic() - self._cache[0] < self.ttl:
                return self._cache[1]
            http = self._http or httpx.Client(timeout=10.0)
            try:
                out = [self._one(ns, lm, http) for ns, lm in registry.modules.items()]
            finally:
                if self._http is None:
                    http.close()
            self._cache = (time.monotonic(), out)
            return out

    def _one(self, ns: str, lm: Any, http: httpx.Client) -> UpdateInfo:
        dist = lm.distribution
        if lm.source in ("core", "builtin") or dist is None:
            return UpdateInfo(ns, dist, None, error="built in")
        try:
            installed = dist_version(dist)
        except PackageNotFoundError:
            installed = None
        if lm.source.startswith("local:"):
            return UpdateInfo(ns, dist, installed, error="local (editable)")
        index = _index_of(lm.source, lm.module.publisher, self.settings)
        if index is None:
            return UpdateInfo(ns, dist, installed, error="no index for its publisher")
        try:
            pre = bool(installed) and Version(installed).is_prerelease
        except InvalidVersion:
            pre = False
        try:
            latest = latest_version(index, dist, http, pre=pre)
        except IndexUnavailable as e:
            return UpdateInfo(ns, dist, installed, index=index, error=str(e))
        return UpdateInfo(ns, dist, installed, latest, index)

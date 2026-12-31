"""The managing org's publisher policy and the service connections
(cross-org.md "Publisher policy" and "Service connections"; V3-D26).

**The managing org** of a home is set by ``tgzr managed-by <org url>`` (a studio's
deployment, or the desktop's Manage view; kept in ``<home>/agent/managing.json``)
or, by default, the first org added to the home. ``tgzr managed-by none`` makes a
personal, unmanaged home, where the user approves each publisher.

**The policy** (:class:`ManagedPolicy`) is the managing org's
``org.publisher_policy`` (``{publisher: index url}``, by default the org's
own trusted publishers). It is cached in ``<home>/agent/publisher_policy.json``
for offline builds. Before any build, every index of the lock must be
accepted; otherwise the build is refused with a sentence naming the org, the
publisher and the index. **Linking never implies publisher trust.**

**Homes with no managing org:** the user approves each new publisher once
(``tgzr approve <index url>`` or ``POST /policy/approve``); approvals are
kept in ``<home>/agent/publisher_approvals.json``.

**Service connections:** a process of org A's client may get org S's token
for app ``for_app`` only when A's ``edge_requirements`` answer declares
``{org: S, for_app}`` (A has an established link to S that granted it) and the
user is signed in to S (:meth:`Connections.allowed`).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from filelock import FileLock
from tgzr.edge.home_manager.home import read_json, write_json

from .policy import AcceptedIndexes, IndexRef, PolicyRefused, needs, normalize_index_url

__all__ = ["Connections", "ManagedPolicy", "Managing", "PublisherApprovalNeeded"]


def _norm(url: str) -> str:
    return url.strip().rstrip("/")


class PublisherApprovalNeeded(PolicyRefused):
    """An unmanaged home: the user has not approved these publishers yet."""

    approvable = True


class Managing:
    """Which org manages this home (``<home>/agent/managing.json``)."""

    def __init__(self, agent_dir: Path, known_orgs: Callable[[], Sequence[str]]) -> None:
        self.file = agent_dir / "managing.json"
        self.known_orgs = known_orgs

    def set(self, org: str | None) -> None:
        """``org``: the managing org's URL; ``None``: an unmanaged home."""
        self.file.parent.mkdir(parents=True, exist_ok=True)
        write_json(self.file, {"managed_by": _norm(org) if org else None})

    def recorded(self) -> tuple[bool, str | None]:
        """``(True, org or None)`` when the home records its managing org (or that it has
        none); ``(False, None)`` when nothing is recorded yet."""
        return self._recorded()

    def _recorded(self) -> tuple[bool, str | None]:
        try:
            data: Any = read_json(self.file)
        except (OSError, ValueError):
            return False, None
        if isinstance(data, dict) and "managed_by" in data:
            value = data["managed_by"]
            return True, (_norm(str(value)) if value else None)
        return False, None

    def observe(self, orgs: Sequence[str]) -> None:
        """Record the first org added as the managing org (desktop.md, V3-D26): called
        while the home has exactly one org, so a later org never takes its place."""
        if len(orgs) == 1 and not self._recorded()[0]:
            self.set(orgs[0])

    def get(self) -> str | None:
        """The managing org; ``None``: an unmanaged home (the user approves each publisher).
        A home that has several orgs and never recorded its first one is treated as
        unmanaged rather than guessed (``tgzr managed-by`` sets it)."""
        recorded, value = self._recorded()
        if recorded:
            return value
        orgs = list(self.known_orgs())
        if len(orgs) == 1:
            self.set(orgs[0])
            return _norm(orgs[0])
        return None


class ManagedPolicy:
    """The publisher policy of the home's managing org, or the user's approvals."""

    def __init__(
        self,
        agent_dir: Path,
        managing: Managing,
        fetch: Callable[[str], Mapping[str, Any]],
        *,
        ttl: float = 300.0,
    ) -> None:
        self.agent_dir = agent_dir
        self.managing = managing
        self.fetch = fetch  # org url -> {"org": name, "accepted": {publisher: url}}
        self.ttl = ttl
        self._cache: tuple[float, str, dict[str, Any]] | None = None
        self._lock = threading.Lock()

    @property
    def cache_file(self) -> Path:
        return self.agent_dir / "publisher_policy.json"

    @property
    def approvals_file(self) -> Path:
        return self.agent_dir / "publisher_approvals.json"

    # -- the managing org's policy ---------------------------------------------------

    def policy(self, org: str) -> dict[str, Any]:
        with self._lock:
            if self._cache and self._cache[1] == org and time.monotonic() - self._cache[0] < self.ttl:
                return self._cache[2]
            try:
                answer = dict(self.fetch(org))
                self.agent_dir.mkdir(parents=True, exist_ok=True)
                write_json(self.cache_file, {"org_url": org, "policy": answer})
            except Exception as e:  # noqa: BLE001 - offline: the cached policy, else refuse
                try:
                    data: Any = read_json(self.cache_file)
                except (OSError, ValueError):
                    data = None
                if not (isinstance(data, dict) and data.get("org_url") == org):
                    raise PolicyRefused(
                        f"the publisher policy of {org} cannot be read ({e}), so no environment can be built"
                    ) from e
                answer = dict(data["policy"])
            self._cache = (time.monotonic(), org, answer)
            return answer

    def invalidate(self) -> None:
        with self._lock:
            self._cache = None

    # -- approvals (unmanaged homes) ------------------------------------------------------

    def approvals(self) -> dict[str, str]:
        try:
            data: Any = read_json(self.approvals_file)
        except (OSError, ValueError):
            return {}
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}

    def approve(self, url: str, name: str = "") -> None:
        """Remember that the user accepts the publisher of ``url`` (unmanaged homes)."""
        self.agent_dir.mkdir(parents=True, exist_ok=True)
        with FileLock(str(self.approvals_file) + ".lock"):
            data = self.approvals()
            data[normalize_index_url(url)] = name or url
            write_json(self.approvals_file, data)

    def revoke(self, url: str) -> bool:
        """Forget an approval (unmanaged homes). Returns whether there was one."""
        with FileLock(str(self.approvals_file) + ".lock"):
            data = self.approvals()
            removed = data.pop(normalize_index_url(url), None) is not None
            if removed:
                write_json(self.approvals_file, data)
        return removed

    # -- PublisherPolicy ---------------------------------------------------------------

    def check(self, indexes: Sequence[IndexRef], *, org: str, what: str) -> None:
        if not indexes:
            return  # nothing to vouch for: the build runs with --no-index (store.py)
        managing = self.managing.get()
        if managing is None:
            approved = self.approvals()
            missing = [i for i in indexes if normalize_index_url(i.url) not in approved]
            if missing:
                commands = " and ".join(f"'tgzr approve {i.url}'" for i in missing)
                raise PublisherApprovalNeeded(
                    f"{what} of {org} {needs(missing)}, which you have not approved on this computer. If you "
                    f"trust {'them' if len(missing) > 1 else 'it'}, approve in TGZR's Manage > Publishers or "
                    f"with {commands}, or let one of your orgs decide for this computer: "
                    "'tgzr managed-by <org url>'.",
                    missing,
                )
            return
        policy = self.policy(managing)
        accepted = {str(k): str(v) for k, v in dict(policy.get("accepted") or {}).items()}
        AcceptedIndexes(accepted, str(policy.get("org") or managing)).check(indexes, org=org, what=what)


class Connections:
    """Service connections declared by each org's ``edge_requirements`` answer."""

    def __init__(self, fetch: Callable[[str], Mapping[str, Any]], ttl: float = 60.0) -> None:
        self.fetch = fetch  # home org url -> its edge_requirements answer
        self.ttl = ttl
        self._known: dict[str, tuple[float, list[dict[str, str]]]] = {}
        self._lock = threading.Lock()

    def remember(self, org: str, answer: Mapping[str, Any]) -> None:
        items = [
            {"org": _norm(str(c.get("org", ""))), "for_app": str(c.get("for_app", ""))}
            for c in answer.get("connections") or []
            if isinstance(c, Mapping)
        ]
        with self._lock:
            self._known[_norm(org)] = (time.monotonic(), items)

    def declared(self, org: str) -> list[dict[str, str]]:
        org = _norm(org)
        with self._lock:
            hit = self._known.get(org)
        if hit is None or time.monotonic() - hit[0] >= self.ttl:
            self.remember(org, self.fetch(org))
            with self._lock:
                hit = self._known[org]
        return list(hit[1])

    def allowed(self, home_org: str, org: str, app: str) -> bool:
        if not app:
            return False
        return {"org": _norm(org), "for_app": app} in self.declared(home_org)

"""The client's UI environment (V3-D22): updates and the user's packages.

The client never builds environments itself. It runs in a lock-hash
environment the agent built (``TGZR_LOCK_HASH``):

* **Updates** (D63, "new versions only on user request"): :meth:`UiEnvironment.check`
  asks the org's ``edge_requirements`` for the UI lock of this client; a
  different ``lock_hash`` than the running one is an available update. The
  agent prefetches it; **Restart** asks the agent to restart the client in it
  (``POST /clients/restart``).
* **The user's packages** (D61, amended): the list is the ``manage/packages``
  user document (it follows the user to their other machines). The agent
  resolves ``org lock + user packages`` with the org lock as constraints into
  an overlay lock (``POST /clients/overlay``) and builds it; the next restart
  uses it.

The two agent endpoints are this module's assumption of the protocol
(``tgzr.edge.agent``'s ``CLIENT_PROTOCOL.md`` names neither yet): when the
agent answers 404, the change is kept in the document and the page says it
applies once the agent supports overlays.
"""

from __future__ import annotations

import enum
import logging
import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from packaging.utils import canonicalize_name
from pydantic import BaseModel
from tgzr.edge.nice_client._version import __version__

if TYPE_CHECKING:
    from tgzr.edge.nice_client.runtime import ClientRuntime
    from tgzr.edge.nice_client.user_documents import UserDocument

__all__ = ["Phase", "UiEnvironment", "UiStatus", "UserPackages"]

log = logging.getLogger("tgzr.edge.nice_client.ui_env")

EDGE_QUERY = "edge_requirements.edge_requirements"
CLIENT_DISTRIBUTION = "tgzr.edge.nice_client"


class UserPackages(BaseModel):
    """The ``manage/packages`` user document: the user's own packages."""

    packages: list[str] = []  # PEP 508 requirements, as the user gave them


class Phase(enum.StrEnum):
    IDLE = "idle"
    CHECKING = "checking"
    BUILDING = "building"  # the agent builds the next environment (overlay or update)
    BUILT = "built"  # a next environment is ready: restart to use it
    RESTARTING = "restarting"


@dataclass
class UiStatus:
    """What the org asks this client to run, against what it runs."""

    running: str  # the running lock hash ("dev" in --dev-repo mode, "" unknown)
    org_lock: str | None = None  # the org's UI lock hash for this client; None: conflict or not asked
    plugins: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    conflicts: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    errors: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    indexes: list[str] = field(default_factory=list[str])
    # A UI environment the agent built for this org and keeps for the next restart
    # (the user's packages, or a newer client after the TGZR executable was updated).
    pending: str | None = None
    # UI environments the agent could not build for this org (lock hash -> why; tried again later).
    failed: dict[str, str] = field(default_factory=dict[str, str])

    @property
    def update_failed(self) -> bool:
        """The agent could not build the update, and has nothing else to offer: a restart
        would start the same environment again."""
        return bool(self.failed) and not self.pending

    @property
    def update_available(self) -> bool:
        return (
            bool(self.org_lock)
            and self.running not in ("", "dev")
            and self.org_lock != self.running
            and not self.update_failed
        )

    @property
    def restart_ready(self) -> bool:
        """A restart changes the running environment."""
        return bool(self.pending) and self.pending != self.running and self.running != "dev"


class UiEnvironment:
    """Updates and the user's packages of one client (``runtime.ui_env``)."""

    def __init__(self, runtime: ClientRuntime, packages: UserDocument[UserPackages] | None = None) -> None:
        self.runtime = runtime
        self.packages_document = packages
        self.phase = Phase.IDLE
        self.status: UiStatus | None = None
        self.error: str | None = None  # the last check's or build's failure, as a sentence
        self.note: str = ""  # what the page should say about the last change
        self.version = 0  # counts changes: pages follow it
        self._lock = threading.Lock()

    def _changed(self) -> None:
        self.version += 1

    # -- updates -------------------------------------------------------------------------

    def check(self) -> UiStatus:
        """Ask the org (blocking). Raises the session's errors."""
        from tgzr.edge.nice_client.agent import host_target

        session = self.runtime.require_session()
        self.phase = Phase.CHECKING
        self._changed()
        try:
            answer = session.q(EDGE_QUERY, {"client": f"{CLIENT_DISTRIBUTION}=={__version__}", **host_target()})
        except Exception as e:
            self.error = str(e)
            raise
        finally:
            self.phase = Phase.IDLE if self.phase is Phase.CHECKING else self.phase
            self._changed()
        self.status = UiStatus(
            running=self.runtime.lock_hash,
            org_lock=answer.get("lock_hash"),
            plugins=list(answer.get("plugins") or []),
            conflicts=list(answer.get("conflicts") or []),
            errors=list(answer.get("errors") or []),
            indexes=list(answer.get("indexes") or []),
        )
        self.status.pending, self.status.failed = self._agent_state()
        self.error = None
        self._changed()
        return self.status

    def _agent_state(self) -> tuple[str | None, dict[str, str]]:
        """The agent's pending UI environment for this org, and those it could not build
        (None and {} when it has none, or cannot say: an older agent)."""
        agent = self.runtime.agent
        if agent is None:
            return None, {}
        org = self.runtime.org_url.rstrip("/")
        try:
            rows = agent.clients()
        except Exception as e:  # noqa: BLE001 - an older agent, or none: nothing shown
            log.info("cannot ask the agent for a pending UI environment: %s", e)
            return None, {}
        row = next((r for r in rows if str(r.get("org", "")).rstrip("/") == org), None)
        if row is None:
            return None, {}
        pending = row.get("pending")
        failed = row.get("ui_failed") or {}
        return (str(pending) if pending else None), {str(k): str(v) for k, v in dict(failed).items()}

    def restart(self) -> None:
        """Ask the agent to restart this client in its current UI environment
        (the update, or the overlay). Raises ``RuntimeError`` with a sentence."""
        agent = self.runtime.agent
        if agent is None:
            raise RuntimeError("this client was not started by TGZR: close it and start it again")
        from tgzr.edge.agent.client import AgentError

        self.phase = Phase.RESTARTING
        self._changed()
        try:
            agent.client._json("POST", "/clients/restart", {"org": self.runtime.org_url})  # noqa: SLF001
        except AgentError as e:
            self.phase = Phase.BUILT
            self._changed()
            if e.status == 404:
                raise RuntimeError(
                    "this TGZR cannot restart a client yet: close this org's view and open it again"
                ) from e
            raise RuntimeError(f"the restart failed: {e}") from e

    # -- the user's packages ---------------------------------------------------------------

    def user_packages(self) -> list[str]:
        if self.packages_document is None:
            return []
        try:
            return list(self.packages_document.load().packages)
        except Exception:  # noqa: BLE001 - a damaged document: start again from none
            return []

    def user_package_names(self) -> set[str]:
        from packaging.requirements import InvalidRequirement, Requirement

        names: set[str] = set()
        for req in self.user_packages():
            try:
                names.add(canonicalize_name(Requirement(req).name))
            except InvalidRequirement:
                continue
        return names

    def set_user_packages(self, packages: list[str]) -> str:
        """Save the list and ask the agent for the overlay (blocking). Returns
        the note for the user. Raises ``ValueError`` for an invalid requirement."""
        from packaging.requirements import InvalidRequirement, Requirement

        clean: list[str] = []
        for p in packages:
            p = p.strip()
            if not p:
                continue
            try:
                req = Requirement(p)
            except InvalidRequirement as e:
                raise ValueError(f"{p!r} is not a package requirement: {e}") from None
            if req.url:
                raise ValueError(f"{p!r} is a URL: packages come from the org's indexes")
            clean.append(p)
        if self.packages_document is not None:
            self.packages_document.save(UserPackages(packages=clean))
        return self.build_overlay(clean)

    def build_overlay(self, packages: list[str]) -> str:
        agent = self.runtime.agent
        if agent is None:
            self.note = "Saved. Your packages are installed when TGZR starts this org."
            self._changed()
            return self.note
        from tgzr.edge.agent.client import AgentError

        with self._lock:
            self.phase = Phase.BUILDING
            self._changed()
            try:
                answer = agent.client._json(  # noqa: SLF001
                    "POST", "/clients/overlay", {"org": self.runtime.org_url, "packages": packages}
                )
            except AgentError as e:
                self.phase = Phase.IDLE
                if e.status == 404:
                    self.note = "Saved. This TGZR does not build your own packages yet: they apply once it does."
                    self._changed()
                    return self.note
                self.error = str(e)
                self._changed()
                raise RuntimeError(str(e)) from e
            if self.runtime.lock_hash == "dev":
                # --dev-repo: the client runs the repository's .venv, and a restart too.
                self.phase = Phase.IDLE
                self.note = (
                    "Saved. This client runs the repository's environment (--dev-repo): "
                    "your apps apply when TGZR runs without it."
                )
                self._changed()
                return self.note
            changed = answer.get("lock_hash") and answer.get("lock_hash") != self.runtime.lock_hash
            self.phase = Phase.BUILT if changed else Phase.IDLE
            self.note = "Ready: restart to use them." if changed else "Nothing to change."
            self._changed()
            return self.note

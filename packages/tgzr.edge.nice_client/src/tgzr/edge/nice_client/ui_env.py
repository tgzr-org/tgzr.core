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

Both agent endpoints are in ``tgzr.edge.agent``'s ``CLIENT_PROTOCOL.md``; the
agent ships with the client, so a refusal is an error.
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
# How often the client asks the org whether its UI changed, so the header's "update
# available" chip shows without opening Manage > Updates (applying stays on request, D63).
UPDATE_CHECK_INTERVAL = 15 * 60.0
RETRY_INTERVAL = 60.0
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
    # From the agent (None until it derived one): the org's UI lock it last derived an
    # environment from, and that environment, which also has the user's own packages.
    agent_org_lock: str | None = None
    agent_target: str | None = None
    # The package indexes the user may approve to get the environment wanted now (``name``,
    # ``url``): the publisher policy refused them, on a computer without a managing org.
    approvals: list[dict[str, str]] = field(default_factory=list[dict[str, str]])

    @property
    def update_failed(self) -> bool:
        """The agent could not build the update, and has nothing else to offer: a restart
        would start the same environment again."""
        return bool(self.failed) and not self.pending

    @property
    def update_available(self) -> bool:
        """The org's lock changed since the agent last took it into account, or the agent
        targets another environment than the running one. The org's lock alone is never
        the running one when the user has packages of their own: it is compared with what
        the agent derived from it, not with the running hash."""
        if not self.org_lock or self.running in ("", "dev") or self.update_failed:
            return False
        return self.org_lock != self.agent_org_lock or self.agent_target != self.running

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
        self.next_target: str | None = None  # the environment the last change of packages asked for
        self.version = 0  # counts changes: pages follow it
        self._lock = threading.Lock()

    def _changed(self) -> None:
        self.version += 1

    # -- updates -------------------------------------------------------------------------

    def check(self) -> UiStatus:
        """Ask the org (blocking). Raises the session's errors.

        It is asked for the client the agent installs, not for the running one: after TGZR was
        updated the running client is older until its restart, and what the org's packages need
        with it (a conflict, often) concerns nobody any more."""
        from tgzr.edge.nice_client.agent import host_target

        session = self.runtime.require_session()
        before = Phase.IDLE if self.phase is Phase.CHECKING else self.phase  # an installation goes on
        self.phase = Phase.CHECKING
        self._changed()
        try:
            state = self._agent_state()
            answer = session.q(EDGE_QUERY, {"client": state["client"], **host_target()})
        except Exception as e:
            self.error = str(e)
            raise
        finally:
            self.phase = before if self.phase is Phase.CHECKING else self.phase
            self._changed()
        self.status = UiStatus(
            running=self.runtime.lock_hash,
            org_lock=answer.get("lock_hash"),
            plugins=list(answer.get("plugins") or []),
            conflicts=list(answer.get("conflicts") or []),
            errors=list(answer.get("errors") or []),
            indexes=list(answer.get("indexes") or []),
            pending=state["pending"],
            failed=state["failed"],
            agent_org_lock=state["org_lock"],
            agent_target=state["target"],
            approvals=state["approvals"],
        )
        self.error = None
        self._changed()
        return self.status

    def check_quietly(self) -> UiStatus | None:
        """:meth:`check` for the background: None when the org cannot say now (not signed
        in, offline...), logged only; the pages show their own errors."""
        if self.phase is not Phase.IDLE or self.runtime.session is None or not self.runtime.session.signed_in():
            return None
        try:
            return self.check()
        except Exception as e:  # noqa: BLE001 - tried again at the next interval
            log.info("update check failed: %s", e)
            return None

    def watch(self, interval: float = UPDATE_CHECK_INTERVAL, stop: threading.Event | None = None) -> threading.Thread:
        """Check now, then every ``interval`` seconds, in a daemon thread (the client's
        startup); every minute at most until a check succeeds (signed in later, the org
        back). ``stop`` ends it (tests)."""
        stop = stop or threading.Event()

        def run() -> None:
            while True:
                checked = self.check_quietly() is not None
                if stop.wait(interval if checked else min(interval, RETRY_INTERVAL)):
                    return

        thread = threading.Thread(target=run, name="tgzr-update-check", daemon=True)
        thread.start()
        return thread

    def _agent_state(self) -> dict[str, Any]:
        """What the agent says of this org's UI environments: ``pending`` (built, waiting for
        a restart), ``failed`` (could not be built: lock hash -> why), ``org_lock`` and
        ``target`` (the org's lock it last used, and the environment that means here), and
        ``approvals`` (the indexes the user may approve to have ``target``). None and empty
        when it has none. ``client``: the client it installs, this one without an agent (or
        with one before 0.401.6, which does not say). Raises ``OrgUnavailable`` when the agent does not answer."""
        from tgzr.edge.nice_client.session import OrgUnavailable

        state: dict[str, Any] = {"pending": None, "failed": {}, "org_lock": None, "target": None, "approvals": []}
        state["client"] = f"{CLIENT_DISTRIBUTION}=={__version__}"
        agent = self.runtime.agent
        if agent is None:
            return state
        org = self.runtime.org_url.rstrip("/")
        try:
            rows = agent.clients()
        except Exception as e:
            raise OrgUnavailable(f"the TGZR agent cannot say which UI environments it built: {e}") from e
        row = next((r for r in rows if str(r.get("org", "")).rstrip("/") == org), None)
        if row is None:
            return state
        for key, field_name in (("pending", "pending"), ("org_lock", "ui_org_lock"), ("target", "ui_target")):
            value = row.get(field_name)
            state[key] = str(value) if value else None
        state["failed"] = {str(k): str(v) for k, v in dict(row.get("ui_failed") or {}).items()}
        state["approvals"] = list(dict(row.get("ui_approvals") or {}).get(state["target"]) or [])
        state["client"] = str(row.get("ui_client") or state["client"])
        return state

    def ask_approval(self) -> bool:
        """The desktop asks the user to approve ``status.approvals`` (blocking until they
        answer); then the agent builds the update, which :meth:`next_state` follows. Whether
        they approved. Raises ``RuntimeError`` with a sentence for the user."""
        from tgzr.edge.agent.client import AgentError

        agent = self.runtime.agent
        if agent is None:
            raise RuntimeError("this client was not started by TGZR: approve with 'tgzr approve <index url>'")
        try:
            answer = agent.ask_approval()
        except AgentError as e:
            if e.status == 409:
                commands = " and ".join(f"'tgzr approve {i['url']}'" for i in (self.status or UiStatus("")).approvals)
                raise RuntimeError(f"no TGZR window is open to ask you. In a terminal: {commands}") from e
            raise RuntimeError(str(e)) from e
        lock_hash = answer.get("lock_hash")
        if lock_hash and lock_hash != self.runtime.lock_hash:
            self.next_target, self.phase = str(lock_hash), Phase.BUILT
            self._changed()
        return bool(answer.get("approved"))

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
            agent.restart()
        except AgentError as e:
            self.phase = Phase.BUILT
            self._changed()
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
            self.next_target = str(answer["lock_hash"]) if changed else None
            # The agent builds it in the background: next_state() says when it is ready.
            self.note = "Saved: installing them on this computer..." if changed else "Nothing to change."
            self._changed()
            return self.note

    def next_state(self) -> tuple[str, str]:
        """Where the environment of the last change of packages is (blocking: asks the
        agent): ``("ready", "")`` (built: a restart uses it), ``("building", "")``,
        ``("failed", why)``, or ``("none", "")`` when no change waits. Raises
        ``OrgUnavailable`` when the agent does not answer."""
        target = self.next_target
        if target is None or self.phase is not Phase.BUILT:
            return "none", ""
        state = self._agent_state()
        if target in state["failed"]:
            return "failed", state["failed"][target]
        if state["pending"] == target:
            return "ready", ""
        if state["target"] not in (None, target):
            return "none", ""  # the org changed its lock since: another one is wanted now
        return "building", ""

    @property
    def installing(self) -> bool:
        """:meth:`next_state` is "building", as of the last :meth:`check`."""
        target, status = self.next_target, self.status
        if target is None or status is None or self.phase is not Phase.BUILT:
            return False
        return target not in status.failed and status.pending != target and status.agent_target in (None, target)

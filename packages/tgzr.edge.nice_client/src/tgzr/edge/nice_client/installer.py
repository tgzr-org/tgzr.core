"""Installing the user's packages from an app (client API 2.6, D70; V3-D22).

The builtin ``manage`` app provides :class:`PackageInstaller`, a service
(D65): an app such as the hub installs or removes one of the user's packages
in one call, and the user restarts to use it::

    from tgzr.edge.nice_client.installer import PackageInstaller

    installer = app.require(PackageInstaller)
    await run.io_bound(installer.get().install, "acme.notes")   # blocking

In client API 3 the packages are an overlay on the org's UI lock, resolved
and built by the agent (:mod:`.ui_env`); the contract is unchanged.

Errors are :class:`InstallError`: ``message`` is a plain sentence for the
user, ``details`` the agent's text. A failed install changes nothing.
"""

from __future__ import annotations

import enum
import logging
import re
import threading
from abc import abstractmethod
from dataclasses import dataclass
from importlib import metadata

from packaging.utils import canonicalize_name
from tgzr.edge.nice_client.services import Service
from tgzr.edge.nice_client.ui_env import Phase, UiEnvironment


class Origin(enum.StrEnum):
    """Who installs a package the user cannot remove."""

    CLIENT = "client"  # part of TGZR (the client and its dependencies)
    ORG = "org"  # the org's UI lock (edge_requirements)


__all__ = [
    "ClientInstaller",
    "Origin",
    "InstallError",
    "PackageInstaller",
    "PackageState",
    "PackageStatus",
    "editable_source",
    "plain_error",
]

log = logging.getLogger("tgzr.edge.nice_client.installer")


class InstallError(Exception):
    """An install or a removal that did not happen (nothing changed)."""

    def __init__(self, message: str, details: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.details = details


class PackageState(enum.StrEnum):
    AVAILABLE = "available"  # not installed
    INSTALLED = "installed"  # one of the user's packages, in the running venv
    PROVIDED = "provided"  # installed for the org or as the client: not the user's to remove
    INSTALL_PENDING = "install_pending"  # saved: in the next venv, after a restart
    REMOVE_PENDING = "remove_pending"  # removed: gone after a restart


@dataclass(frozen=True)
class PackageStatus:
    name: str  # canonical
    state: PackageState
    installed: str | None  # the version in the running venv
    origin: Origin | None = None  # for PROVIDED: the client or the org
    editable: str | None = None  # installed editable: its source folder (a development install)


def editable_source(name: str) -> str | None:
    """The source folder of an editable install of ``name`` (its ``direct_url.json``,
    PEP 610), else None."""
    import json
    import urllib.parse
    import urllib.request

    try:
        text = metadata.distribution(name).read_text("direct_url.json")
    except metadata.PackageNotFoundError:
        return None
    if not text:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not (data.get("dir_info") or {}).get("editable"):
        return None
    url = str(data.get("url", ""))
    if url.startswith("file:"):
        return urllib.request.url2pathname(urllib.parse.urlparse(url).path)
    return url or None


class PackageInstaller(Service):
    """The contract: the user's packages, one at a time."""

    @abstractmethod
    def unavailable(self) -> str:
        """Why nothing can be installed now, as a sentence ("" when it can)."""

    @abstractmethod
    def indexes(self) -> tuple[str, ...]:
        """The package indexes packages are installed from, in priority
        order: the org's, then the client's."""

    def load_indexes(self) -> str:
        """Ask the org for :meth:`indexes` when they are not known yet
        (blocking: one org query). Returns why there are none, as a sentence
        for the user ("" when there are, or when there is no one to ask)."""
        return ""

    @abstractmethod
    def status(self, name: str) -> PackageStatus: ...

    def dev_environment(self) -> bool:
        """The client runs a development environment (``tgzr --dev-repo``): installs,
        updates and removals are saved, but only apply when TGZR runs without it."""
        return False

    @abstractmethod
    def install(self, name: str) -> None:
        """Add ``name`` to the user's packages and build the next venv
        (blocking; minutes at worst). Raises :class:`InstallError`."""

    @abstractmethod
    def remove(self, name: str) -> None:
        """Remove one of the user's packages and build the next venv
        (blocking). Raises :class:`InstallError`."""

    @property
    @abstractmethod
    def restart_needed(self) -> bool:
        """A new venv is built: restart to use it."""

    @abstractmethod
    def restart(self) -> None:
        """Restart into the new venv. Raises :class:`InstallError`."""


_PLAIN = (
    (r"No solution found|unsatisfiable|conflict", "It does not work with what is already installed."),
    (
        r"not found in the package registry|was not found in|No matching distribution|is not on",
        "It is not available from your organization's sources.",
    ),
    (r"requires-python|Python>=|incompatible with the current Python", "It does not support this computer's Python."),
    (r"no package index", "Your organization gives no source to install apps from."),
    (
        r"(Connect|Read)(Error|Timeout)|Failed to fetch|Could not connect|Network|timed out",
        "The package source could not be reached: check your connection.",
    ),
)


def plain_error(details: str) -> str:
    """A sentence for the user from uv's (or the build's) error text."""
    for pattern, message in _PLAIN:
        if re.search(pattern, details, re.IGNORECASE):
            return message
    return "Something went wrong."


class ClientInstaller(PackageInstaller):
    """The implementation over the client's :class:`~.ui_env.UiEnvironment`:
    the builtin ``manage`` app provides it. Its state is per instance (one
    per client), not class-level."""

    def __init__(self, app) -> None:  # noqa: ANN001 - the providing NiceApp
        super().__init__(app)
        self._lock = threading.Lock()
        self._removed: set[str] = set()  # removed by this process: gone after the restart
        self._loading = threading.Lock()  # one org query for the indexes at a time

    def _env(self) -> UiEnvironment | None:
        return self.provider.context.runtime.ui_env

    def unavailable(self) -> str:
        env = self._env()
        if env is None:
            return "Installing apps is turned off for this client."
        if env.phase in (Phase.CHECKING, Phase.BUILDING):
            return "An update is in progress: try again in a moment."
        if env.phase is Phase.RESTARTING:
            return "The app is restarting."
        session = self.provider.context.session
        if session is None or not session.signed_in():
            return "Sign in to your organization to install apps."
        return ""

    def indexes(self) -> tuple[str, ...]:
        env = self._env()
        return tuple(env.status.indexes) if env is not None and env.status is not None else ()

    def load_indexes(self) -> str:
        env = self._env()
        if env is None or self.indexes():
            return ""
        session = self.provider.context.session
        if session is None or not session.signed_in():
            return "Sign in to your organization to see its apps."
        with self._loading:
            if self.indexes():  # another caller asked meanwhile
                return ""
            try:
                env.check()
            except Exception as e:  # noqa: BLE001 - told to the user, the details logged
                log.warning("cannot ask the org for its package indexes: %s", e)
                return f"Your organization could not be asked for its apps: {e}"
        return ""

    def dev_environment(self) -> bool:
        return self.provider.context.runtime.lock_hash == "dev"

    def _org_packages(self) -> set[str]:
        env = self._env()
        if env is None or env.status is None:
            return set()
        return {canonicalize_name(p.get("name", "")) for p in env.status.plugins}

    def status(self, name: str) -> PackageStatus:
        name = canonicalize_name(name)
        env = self._env()
        try:
            installed: str | None = metadata.version(name)
        except metadata.PackageNotFoundError:
            installed = None
        editable = editable_source(name) if installed else None
        if name == "tgzr-edge-nice-client" or name.replace("-", ".") == "tgzr.edge.nice_client":
            return PackageStatus(name, PackageState.PROVIDED, installed, Origin.CLIENT, editable)
        if name in self._org_packages():
            return PackageStatus(name, PackageState.PROVIDED, installed, Origin.ORG, editable)
        saved = env is not None and name in env.user_package_names()
        if saved:
            state = PackageState.INSTALLED if installed else PackageState.INSTALL_PENDING
            return PackageStatus(name, state, installed, editable=editable)
        if installed and name in self._removed:
            return PackageStatus(name, PackageState.REMOVE_PENDING, installed, editable=editable)
        if installed:  # a dependency of something else: not the user's to remove
            return PackageStatus(name, PackageState.PROVIDED, installed, editable=editable)
        return PackageStatus(name, PackageState.AVAILABLE, None)

    def _change(self, packages: list[str]) -> None:
        why = self.unavailable()
        if why:
            raise InstallError(why)
        if not self._lock.acquire(blocking=False):
            raise InstallError("Another install is in progress: try again in a moment.")
        env = self._env()
        assert env is not None
        before = env.user_packages()
        try:
            env.set_user_packages(packages)
        except ValueError as e:
            raise InstallError(str(e)) from e
        except RuntimeError as e:
            if env.packages_document is not None:
                from tgzr.edge.nice_client.ui_env import UserPackages

                env.packages_document.save(UserPackages(packages=before))
            raise InstallError(plain_error(str(e)), str(e)) from e
        finally:
            self._lock.release()

    def install(self, name: str) -> None:
        env = self._env()
        current = env.user_packages() if env is not None else []
        if canonicalize_name(name) not in (env.user_package_names() if env else set()):
            current = [*current, name]
        self._change(current)
        self._removed.discard(canonicalize_name(name))

    def remove(self, name: str) -> None:
        from packaging.requirements import Requirement

        env = self._env()
        target = canonicalize_name(name)
        current = [p for p in (env.user_packages() if env else []) if canonicalize_name(Requirement(p).name) != target]
        self._change(current)
        self._removed.add(target)

    @property
    def restart_needed(self) -> bool:
        env = self._env()
        if env is None:
            return False
        return env.phase is Phase.BUILT or (env.status is not None and env.status.restart_ready)

    def restart(self) -> None:
        env = self._env()
        if env is None:
            raise InstallError("The app cannot restart itself: close it and start it again.")
        try:
            env.restart()
        except RuntimeError as e:
            raise InstallError("The app cannot restart itself: close it and start it again.", str(e)) from e

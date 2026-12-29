"""The home dir layout (D51)::

    <home>/
      tgzr_home.json                 {"layout": 1, "launcher": [argv of the last launcher],
                                      "last_launch": {"org", "client"},
                                      "default_org_pending": true until the org directory answered}
      orgs/<org-slug>/
        org.json                     {"url", "name"}
        .locks/<name>.lock           HomeManager.file_lock(name), shared by the org's clients and plugins
        client_venvs/<client-slug>/
          client.json                the client spec
          user_packages.json         what the user added on top (requirements, editable folders)
          current                    the active venv number
          instance.lock  build.lock  launch.lock
          instance.json              the ready signal
          logs/  data/
          1/ 2/ 3_failing/ ...       uv projects, never upgraded in place:
            pyproject.toml uv.lock   what the venv holds; edit by hand, then ``uv sync`` there
            .venv/                   the venv
        etc/ apps/ bin/              plugins only
        people/<person>/apps/        plugins only: what is one person's (V3-D94)

Every internal file is read and written here, and JSON files are written
atomically (temp file + ``os.replace``).
"""

from __future__ import annotations

import json
import os
import platform
import re
import secrets
import shutil
import sys
import tempfile
import tomllib
import urllib.request
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from filelock import FileLock, Timeout
from packaging.utils import canonicalize_name
from tgzr.edge.home_manager.errors import (
    AlreadyRunning,
    AmbiguousOrg,
    BuildError,
    LaunchInProgress,
    LayoutTooNew,
    NoLink,
    NoSuchProcess,
    NoSuchVenv,
    NotAHome,
    OrgUnreachable,
    UnknownOrg,
)
from tgzr.edge.home_manager.paths import HOME_FILE, client_slug, normalize_url, org_slug
from tgzr.libs.package_management import (
    Index,
    Project,
    ProjectError,
    PyProject,
    Source,
    UvCallback,
    UVProject,
)

LAYOUT = 1
LINK_PATH = "/_tgzr/launch-link"  # where a running client hands out one-time links
_VENV_NAME = re.compile(r"^(\d+)(_failing)?$")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def write_json(path: Path, data: Any) -> None:
    """Write ``data`` to ``path`` atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def read_json(path: Path) -> Any:
    """``None`` when the file is missing; raises ``ValueError`` when it is damaged."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    try:
        return json.loads(text)
    except ValueError as e:
        raise ValueError(f"{path} is not valid JSON: {e}") from e


# -- values ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ClientSpec:
    """What a client venv starts from (``client.json``). The org never
    chooses it; it only adds plugins on top."""

    package: str
    version: str = ""  # a specifier, e.g. ">=0.1,<1"; empty: any
    extras: tuple[str, ...] = ()  # more requirements, e.g. "some.pkg>=1"
    index_urls: tuple[str, ...] = ()  # empty: uv's default index (PyPI)
    find_links: tuple[str, ...] = ()
    editable: tuple[str, ...] = ()  # local project folders (development)

    @property
    def requirement(self) -> str:
        return f"{self.package}{self.version}"

    def install_step(self) -> InstallStep:
        """The first step of a build. With editables, the client comes from
        its folder: its requirement is left out, since an untagged checkout
        has a dev version that would not satisfy ``version``."""
        reqs = list(self.extras) if self.editable else [self.requirement, *self.extras]
        return InstallStep(tuple(reqs), self.index_urls, self.find_links, self.editable)

    def to_json(self) -> dict[str, Any]:
        return {k: (list(v) if isinstance(v, tuple) else v) for k, v in asdict(self).items()}

    @classmethod
    def from_json(cls, data: Any) -> ClientSpec:
        if not isinstance(data, dict) or not isinstance(data.get("package"), str) or not data["package"]:
            raise ValueError("a client spec needs a 'package'")

        def strings(key: str) -> tuple[str, ...]:
            v = data.get(key, [])
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                raise ValueError(f"client spec {key!r} must be a list of strings")
            return tuple(v)

        return cls(
            package=data["package"],
            version=str(data.get("version") or ""),
            extras=strings("extras"),
            index_urls=strings("index_urls"),
            find_links=strings("find_links"),
            editable=strings("editable"),
        )

    def merged(self, **overrides: Any) -> ClientSpec:
        """This spec with the given fields replaced (``None`` keeps a field)."""
        values = {k: v for k, v in overrides.items() if v is not None}
        for k, v in values.items():
            if isinstance(v, list):
                values[k] = tuple(v)
        return ClientSpec(**{**asdict(self), **values})


@dataclass(frozen=True)
class UserPackages:
    """What the user added to a client on top of its spec and of the org's
    plugins (``user_packages.json``). Every build of the chain includes it."""

    requirements: tuple[str, ...] = ()  # e.g. "some.pkg>=1"
    editable: tuple[str, ...] = ()  # local project folders

    def __bool__(self) -> bool:
        return bool(self.requirements or self.editable)

    def install_step(self, index_urls: Sequence[str] = (), find_links: Sequence[str] = ()) -> InstallStep:
        """The step of a build that installs these, from the given indexes
        and find-links (nothing else when there are none)."""
        return InstallStep(
            self.requirements, tuple(index_urls), tuple(find_links), self.editable, no_index=not index_urls
        )

    def to_json(self) -> dict[str, Any]:
        return {"requirements": list(self.requirements), "editable": list(self.editable)}

    @classmethod
    def from_json(cls, data: Any) -> UserPackages:
        if not isinstance(data, dict):
            raise ValueError("user packages must be an object")

        def strings(key: str) -> tuple[str, ...]:
            v = data.get(key, [])
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                raise ValueError(f"user packages {key!r} must be a list of strings")
            return tuple(v)

        return cls(requirements=strings("requirements"), editable=strings("editable"))


@dataclass(frozen=True)
class Resolution:
    """What a build of some steps would install (:meth:`ClientChain.resolve`)."""

    locked: dict[str, str]  # canonical name -> what is installed (see :func:`locked_packages`)
    lock_text: str  # the ``uv.lock``: give it to :meth:`ClientChain.build` to install exactly this


@dataclass(frozen=True)
class LastLaunch:
    """The (org, client) started last (``last_launch`` in ``tgzr_home.json``)."""

    org: str  # normalized URL
    client: str  # client slug


@dataclass(frozen=True)
class OrgInfo:
    """What an org says about itself without a token (its ``/info``)."""

    url: str  # normalized
    name: str
    version: str


def fetch_org_info(url: str, timeout: float = 5.0) -> OrgInfo:
    """Ask ``<url>/info``. Raises :class:`OrgUnreachable` when the URL does
    not answer, or not as a tgzr org (no ``auth`` in the answer)."""
    url = normalize_url(url)
    try:
        with urllib.request.urlopen(f"{url}/info", timeout=timeout) as r:  # noqa: S310 - http(s), see normalize_url
            data = json.loads(r.read().decode())
    except (OSError, ValueError) as e:
        raise OrgUnreachable(f"{url} is not a reachable tgzr org: {e}") from e
    if not isinstance(data, dict) or "auth" not in data:
        raise OrgUnreachable(f"{url} is not a tgzr org (no auth in /info)")
    return OrgInfo(url, str(data.get("organization") or url), str(data.get("version") or ""))


@dataclass(frozen=True)
class InstallStep:
    """One part of a build: requirements and where they come from. All the
    steps of a build are resolved together (see :func:`build_pyproject`)."""

    requirements: tuple[str, ...] = ()
    index_urls: tuple[str, ...] = ()
    find_links: tuple[str, ...] = ()
    editable: tuple[str, ...] = ()
    no_index: bool = False  # only find_links and editables


def build_pyproject(name: str, steps: Sequence[InstallStep]) -> PyProject:
    """The ``pyproject.toml`` of a venv built from ``steps``: a virtual uv
    project (``package = false``) depending on every step's requirements,
    resolved together.

    * Editables become path sources (``editable = true``), named after the
      folder's ``[project] name``.
    * Indexes are listed in step order (uv takes a package from the first
      index that has it). PyPI stays the last resort only when a step used
      it (no index and not ``no_index``); otherwise the last index replaces
      it. With no index at all and every step ``no_index``: ``no-index``.
    * ``find_links`` are merged.
    * The lock is resolved for this platform only (``environments``).

    Raises ``ValueError`` for an editable folder without a project name."""
    deps: list[str] = []
    sources: dict[str, Source | list[Source]] = {}
    indexes: list[str] = []
    find_links: list[str] = []
    uses_pypi = False
    for step in steps:
        for req in step.requirements:
            if req not in deps:
                deps.append(req)
        for folder in step.editable:
            dist = _project_name(Path(folder))
            sources[dist] = Source(path=str(Path(folder).absolute()), editable=True)
            if dist not in deps:
                deps.append(dist)
        for url in step.index_urls:
            if url not in indexes:
                indexes.append(url)
        for fl in step.find_links:
            if fl not in find_links:
                find_links.append(fl)
        if not step.index_urls and not step.no_index and (step.requirements or step.editable):
            uses_pypi = True
    pyproject = PyProject(project=Project(name=name, version="0", dependencies=deps))
    uv = pyproject.uv
    uv.package = False
    uv.index = [Index(url=url) for url in indexes]
    if indexes and not uses_pypi:
        uv.index[-1].default = True
    if not indexes and not uses_pypi:
        uv.no_index = True
    uv.find_links = find_links
    uv.sources = sources
    uv.environments = [f"sys_platform == '{sys.platform}' and platform_machine == '{platform.machine()}'"]
    return pyproject


def locked_packages(project: UVProject) -> dict[str, str]:
    """What the project's ``uv.lock`` installs: canonical name -> the version,
    followed by where it comes from when that is not an index, e.g.
    ``1.2``, ``0.3 (editable: /src/app)`` or ``(editable: /src/app)`` (a
    project with a dynamic version has none in the lock). The project itself
    is left out. Two projects install the same thing when these are equal.
    Empty without a lock file. Raises ``ProjectError`` for an invalid lock."""
    try:
        data = tomllib.loads(project.lock_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except tomllib.TOMLDecodeError as e:
        raise ProjectError(f"{project.lock_path} is not valid TOML: {e}") from e
    out: dict[str, str] = {}
    for pkg in data.get("package", []):
        source = pkg.get("source") or {}
        if source.get("virtual") == "." or source.get("editable") == "." or "name" not in pkg:
            continue
        parts = [str(pkg["version"])] if "version" in pkg else []
        for kind in ("editable", "directory", "path", "git", "url"):
            if kind in source:
                where = str(source[kind])
                if kind in ("editable", "directory", "path"):  # relative to the project folder
                    where = os.path.normpath(project.path / where)
                parts.append(f"({kind}: {where})")
        out[canonicalize_name(pkg["name"])] = " ".join(parts)
    return out


def _requires_python(version: str) -> str:
    """``==3.12.*`` for ``3.12.4``."""
    return "==" + ".".join(version.split(".")[:2]) + ".*"


def project_name(folder: str | Path) -> str:
    """The ``[project] name`` of the project in ``folder``. Raises
    ``ValueError`` when it has none."""
    return _project_name(Path(folder))


def _project_name(folder: Path) -> str:
    try:
        data = tomllib.loads((folder / "pyproject.toml").read_text(encoding="utf-8"))
        name = data["project"]["name"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise ValueError(f"editable {folder} has no [project] name in its pyproject.toml") from e
    if not isinstance(name, str) or not name:
        raise ValueError(f"editable {folder} has no [project] name in its pyproject.toml")
    return name


@dataclass(frozen=True)
class Venv:
    number: int
    path: Path
    failing: bool = False

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def project(self) -> UVProject:
        return UVProject(self.path)

    @property
    def python(self) -> Path:
        return self.project.python


@dataclass(frozen=True)
class InstanceInfo:
    """``instance.json``: written by the client once it is ready. The file
    is created with mode 0600 (``mkstemp``): it holds secrets.

    * ``url``: a one-time link to the client's UI, given only when the client
      does not open a browser itself (``--no-browser``), so whoever started
      it can.
    * ``port`` and ``link_secret``: while it runs, ``GET
      http://127.0.0.1:<port>/_tgzr/launch-link`` with ``Authorization:
      Bearer <link_secret>`` returns ``{"url": <a new one-time link>}``
      (:meth:`ClientChain.request_link`), e.g. for a launcher that finds the
      client already running."""

    pid: int
    n: int | None
    client_version: str
    started_at: str
    state: str = "ready"
    url: str | None = None
    port: int | None = None
    link_secret: str | None = field(default=None, repr=False)

    @classmethod
    def from_json(cls, data: Any) -> InstanceInfo:
        try:
            return cls(
                pid=int(data["pid"]),
                n=None if data.get("n") is None else int(data["n"]),
                client_version=str(data.get("client_version", "")),
                started_at=str(data.get("started_at", "")),
                state=str(data.get("state", "")),
                url=None if data.get("url") is None else str(data["url"]),
                port=None if data.get("port") is None else int(data["port"]),
                link_secret=None if data.get("link_secret") is None else str(data["link_secret"]),
            )
        except (KeyError, TypeError, ValueError) as e:
            raise ValueError(f"invalid instance.json: {e}") from e


# -- home -----------------------------------------------------------------------------


class Home:
    """A tgzr home: a folder holding ``tgzr_home.json``."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path).absolute()

    def __repr__(self) -> str:
        return f"Home({str(self.path)!r})"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Home) and other.path == self.path

    def __hash__(self) -> int:
        return hash(self.path)

    @property
    def _file(self) -> Path:
        return self.path / HOME_FILE

    @property
    def orgs_dir(self) -> Path:
        return self.path / "orgs"

    @classmethod
    def create(cls, path: Path) -> Home:
        """Make ``path`` a home (it may exist); an existing home is opened."""
        path = Path(path).absolute()
        if (path / HOME_FILE).is_file():
            return cls.open(path)
        path.mkdir(parents=True, exist_ok=True)
        write_json(path / HOME_FILE, {"layout": LAYOUT, "launcher": None})
        return cls(path)

    @classmethod
    def open(cls, path: Path) -> Home:
        path = Path(path).absolute()
        try:
            data = read_json(path / HOME_FILE)
        except ValueError as e:
            raise NotAHome(str(e)) from e
        if data is None:
            raise NotAHome(f"{path} is not a tgzr home (no {HOME_FILE})")
        if not isinstance(data, dict) or not isinstance(data.get("layout"), int):
            raise NotAHome(f"{path / HOME_FILE} has no layout number")
        if data["layout"] > LAYOUT:
            raise LayoutTooNew(
                f"{path} uses home layout {data['layout']}; this tgzr.edge.home_manager knows up to {LAYOUT}: upgrade it"
            )
        return cls(path)

    def _data(self) -> dict[str, Any]:
        data = read_json(self._file)
        if not isinstance(data, dict):
            raise NotAHome(f"{self.path} is not a tgzr home (no {HOME_FILE})")
        return data

    @property
    def launcher_command(self) -> list[str] | None:
        """The argv of the last launcher that started a client here."""
        cmd = self._data().get("launcher")
        return list(cmd) if isinstance(cmd, list) and cmd else None

    @launcher_command.setter
    def launcher_command(self, cmd: Sequence[str] | None) -> None:
        data = self._data()
        data["launcher"] = list(cmd) if cmd else None
        write_json(self._file, data)

    @property
    def default_org_pending(self) -> bool:
        """The home waits for the org directory's default org: set by the desktop when it
        creates a home without an org, cleared once the directory answered (with an org or
        none) or the home got an org another way."""
        return self._data().get("default_org_pending") is True

    @default_org_pending.setter
    def default_org_pending(self, pending: bool) -> None:
        data = self._data()
        if pending:
            data["default_org_pending"] = True
        else:
            data.pop("default_org_pending", None)
        write_json(self._file, data)

    @property
    def last_launch(self) -> LastLaunch | None:
        """The (org, client) a launcher started last, if the home still has
        it (its org record and its client spec)."""
        data = self._data().get("last_launch")
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("org"), str)
            or not isinstance(data.get("client"), str)
        ):
            return None
        try:
            last = LastLaunch(normalize_url(data["org"]), client_slug(data["client"]))
            if not self.has_org(last.org) or self.org(last.org).client(last.client).spec is None:
                return None
        except ValueError:
            return None
        return last

    @last_launch.setter
    def last_launch(self, last: LastLaunch | None) -> None:
        data = self._data()
        data["last_launch"] = asdict(last) if last is not None else None
        write_json(self._file, data)

    def orgs(self) -> list[OrgHome]:
        if not self.orgs_dir.is_dir():
            return []
        out = []
        for p in sorted(self.orgs_dir.iterdir()):
            if (p / "org.json").is_file():
                try:
                    out.append(OrgHome.load(self, p))
                except ValueError:
                    continue  # damaged: not listed
        return out

    def has_org(self, url: str) -> bool:
        return (self.orgs_dir / org_slug(url) / "org.json").is_file()

    def org(self, url: str) -> OrgHome:
        url = normalize_url(url)
        path = self.orgs_dir / org_slug(url)
        if not (path / "org.json").is_file():
            raise UnknownOrg(f"no org {url} in the home {self.path}")
        return OrgHome.load(self, path)

    def org_named(self, name: str) -> OrgHome:
        """The org recorded under this display name (case and surrounding
        spaces ignored). Raises :class:`UnknownOrg`, or :class:`AmbiguousOrg`
        when several orgs have it."""
        wanted = name.strip().casefold()
        orgs = self.orgs()
        found = [o for o in orgs if o.name.strip().casefold() == wanted]
        if len(found) == 1:
            return found[0]
        if found:
            raise AmbiguousOrg(
                f"several orgs are named {name.strip()!r} in the home {self.path}: give the URL of one of "
                f"{', '.join(o.url for o in found)}"
            )
        known = ", ".join(sorted({o.name for o in orgs})) or "none"
        raise UnknownOrg(f"no org named {name.strip()!r} in the home {self.path} (known: {known})")

    def add_org(self, url: str, name: str | None = None) -> OrgHome:
        """Record an org (idempotent); ``name`` replaces the display name."""
        url = normalize_url(url)
        path = self.orgs_dir / org_slug(url)
        org = OrgHome.load(self, path) if (path / "org.json").is_file() else OrgHome(self, path, url, name or url)
        if name:
            org.name = name
        org.save()
        return org

    def remove_org(self, url: str) -> None:
        """Delete an org's folder: its record, every client chain and its
        plugins' files (``etc``, ``apps``, ``bin``). Tokens are not kept in
        the home and stay where they are. Raises :class:`UnknownOrg`, and
        :class:`AlreadyRunning` or :class:`LaunchInProgress` when one of its
        clients is in use (nothing is deleted then)."""
        org = self.org(url)
        chains = org.clients()
        held = []
        try:
            for chain in chains:
                held.extend(chain._hold_for_removal())
            self._forget_last_launch(org.url, None)
            shutil.rmtree(org.path, ignore_errors=True)
        finally:
            for lock in held:
                lock.release()
        shutil.rmtree(org.path, ignore_errors=True)  # Windows: the lock files, once released
        if org.path.exists():
            raise OSError(f"could not delete {org.path}")

    def _forget_last_launch(self, org_url: str, client: str | None) -> None:
        data = self._data()
        last = data.get("last_launch")
        if isinstance(last, dict) and last.get("org") == org_url and client in (None, last.get("client")):
            data["last_launch"] = None
            write_json(self._file, data)


class OrgHome:
    def __init__(self, home: Home, path: Path, url: str, name: str) -> None:
        self.home = home
        self.path = path
        self.url = url
        self.name = name

    def __repr__(self) -> str:
        return f"OrgHome({self.url!r})"

    @classmethod
    def load(cls, home: Home, path: Path) -> OrgHome:
        data = read_json(path / "org.json")
        if not isinstance(data, dict) or not isinstance(data.get("url"), str):
            raise ValueError(f"{path / 'org.json'} has no url")
        url = normalize_url(data["url"])
        return cls(home, path, url, str(data.get("name") or url))

    def save(self) -> None:
        write_json(self.path / "org.json", {"url": self.url, "name": self.name})

    @property
    def slug(self) -> str:
        return self.path.name

    def _plugin_dir(self, name: str) -> Path:
        p = self.path / name
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def etc(self) -> Path:
        return self._plugin_dir("etc")

    @property
    def apps(self) -> Path:
        return self._plugin_dir("apps")

    @property
    def bin(self) -> Path:
        return self._plugin_dir("bin")

    @property
    def clients_dir(self) -> Path:
        return self.path / "client_venvs"

    def clients(self) -> list[ClientChain]:
        if not self.clients_dir.is_dir():
            return []
        return [ClientChain(self, p.name) for p in sorted(self.clients_dir.iterdir()) if p.is_dir()]

    def client(self, slug_or_dist: str) -> ClientChain:
        return ClientChain(self, client_slug(slug_or_dist))

    def remove_client(self, slug_or_dist: str) -> None:
        """Delete a client chain: its spec, venvs, logs and settings. A
        chain that does not exist is not an error. Raises
        :class:`AlreadyRunning` or :class:`LaunchInProgress` when it is in
        use (nothing is deleted then)."""
        chain = self.client(slug_or_dist)
        if not chain.path.is_dir():
            return
        held = chain._hold_for_removal()
        try:
            self.home._forget_last_launch(self.url, chain.slug)
            shutil.rmtree(chain.path, ignore_errors=True)
        finally:
            for lock in held:
                lock.release()
        shutil.rmtree(chain.path, ignore_errors=True)  # Windows: the lock files, once released
        if chain.path.exists():
            raise OSError(f"could not delete {chain.path}")

    def file_lock(self, name: str) -> FileLock:
        """A lock shared by every process working on this org (its clients
        and their plugins), e.g. around changes to ``etc/``."""
        if not re.fullmatch(r"[A-Za-z0-9._-]+", name):
            raise ValueError(f"invalid lock name {name!r}")
        d = self.path / ".locks"
        d.mkdir(parents=True, exist_ok=True)
        return FileLock(d / f"{name}.lock")


class _HeldLock:
    """A lock already acquired; release it, or use it as a context manager."""

    def __init__(self, lock: FileLock) -> None:
        self._lock = lock

    def release(self) -> None:
        self._lock.release()

    def __enter__(self) -> _HeldLock:
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


class ClientChain:
    """One client's venvs for one org: ``client_venvs/<client-slug>/``."""

    def __init__(self, org: OrgHome, slug: str) -> None:
        self.org = org
        self.slug = slug
        self.path = org.clients_dir / slug

    def __repr__(self) -> str:
        return f"ClientChain({self.org.url!r}, {self.slug!r})"

    # -- spec --------------------------------------------------------------------------

    @property
    def spec(self) -> ClientSpec | None:
        data = read_json(self.path / "client.json")
        return None if data is None else ClientSpec.from_json(data)

    def save_spec(self, spec: ClientSpec) -> None:
        write_json(self.path / "client.json", spec.to_json())

    @property
    def user_packages(self) -> UserPackages:
        """What the user added to this client (empty when nothing was)."""
        data = read_json(self.path / "user_packages.json")
        return UserPackages() if data is None else UserPackages.from_json(data)

    def save_user_packages(self, packages: UserPackages) -> None:
        write_json(self.path / "user_packages.json", packages.to_json())

    # -- folders -----------------------------------------------------------------------

    @property
    def logs_dir(self) -> Path:
        p = self.path / "logs"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def data_dir(self) -> Path:
        """The client's own settings (never plugins')."""
        p = self.path / "data"
        p.mkdir(parents=True, exist_ok=True)
        return p

    # -- venvs -------------------------------------------------------------------------

    def venvs(self) -> list[Venv]:
        """Every venv folder, failing ones included, by number."""
        if not self.path.is_dir():
            return []
        out = []
        for p in self.path.iterdir():
            m = _VENV_NAME.match(p.name)
            if m and p.is_dir():
                out.append(Venv(int(m.group(1)), p, failing=bool(m.group(2))))
        return sorted(out, key=lambda v: (v.number, v.failing))

    def names(self) -> list[str]:
        return [v.name for v in self.venvs()]

    def next_number(self) -> int:
        return max((v.number for v in self.venvs()), default=0) + 1

    def venv(self, n: int) -> Venv:
        """The usable (not failing, with an interpreter) venv ``n``."""
        v = Venv(n, self.path / str(n))
        if not v.python.exists():
            raise NoSuchVenv(f"{self} has no usable venv {n}")
        return v

    @property
    def _current_file(self) -> Path:
        return self.path / "current"

    def current_number(self) -> int | None:
        try:
            text = self._current_file.read_text().strip()
        except FileNotFoundError:
            return None
        return int(text) if text.isdigit() else None

    def current(self) -> Venv | None:
        n = self.current_number()
        if n is None:
            return None
        try:
            return self.venv(n)
        except NoSuchVenv:
            return None

    def switch(self, n: int) -> Venv:
        venv = self.venv(n)
        _write_text(self._current_file, str(n))
        return venv

    def previous_working(self, before: int | None = None) -> Venv | None:
        """The newest usable venv older than ``before`` (default: the current number)."""
        before = before if before is not None else self.current_number()
        for v in reversed(self.venvs()):
            if v.failing or (before is not None and v.number >= before):
                continue
            if v.python.exists():
                return v
        return None

    def mark_failing(self, n: int) -> Venv:
        """Rename venv ``n`` to ``<n>_failing`` (kept until the user deletes it)."""
        src = self.path / str(n)
        dst = self.path / f"{n}_failing"
        if not src.is_dir():
            raise NoSuchVenv(f"{self} has no venv {n}")
        os.replace(src, dst)
        return Venv(n, dst, failing=True)

    def prune(self) -> list[str]:
        """Delete the venvs that are not the current one, the previous
        working one, newer ones or failing ones. Errors (a folder in use on
        Windows) are ignored. Returns the names it tried to delete."""
        current = self.current_number()
        if current is None:
            return []
        prev = self.previous_working(current)
        keep = {current} | ({prev.number} if prev is not None else set())
        removed = []
        for v in self.venvs():
            if v.failing or v.number in keep or v.number > current:
                continue
            shutil.rmtree(v.path, ignore_errors=True)
            removed.append(v.name)
        return removed

    def build(
        self,
        steps: Sequence[InstallStep],
        *,
        python: str | Path | None = None,
        on_event: UvCallback | None = None,
        lock_text: str | None = None,
    ) -> Venv:
        """Build the next venv under ``build.lock``: a uv project whose
        ``pyproject.toml`` comes from ``steps`` (:func:`build_pyproject`),
        then ``uv sync``. With ``lock_text`` (from :meth:`resolve`), exactly
        that lock is installed: the build fails if the steps no longer match
        it. ``on_event`` gets uv's output as it runs (from other threads).
        Not switched to. Raises :class:`BuildError` (the folder is removed),
        also when another build holds the lock."""
        try:
            lock = self.build_lock()
        except AlreadyRunning as e:
            raise BuildError(str(e)) from e
        with lock:
            n = self.next_number()
            path = self.path / str(n)
            try:
                pyproject = build_pyproject(f"{self.slug}-venv", steps)
                project = UVProject.create(
                    path, pyproject, python=python if python is not None else sys.executable, on_event=on_event
                )
                version = project.python_version()
                if version:
                    # Lock for this interpreter and platform only (D48: the client
                    # venv is never moved), not a universal resolution.
                    pyproject.project.requires_python = _requires_python(version)
                    project.save(pyproject)
                if lock_text is not None:
                    _write_text(project.lock_path, lock_text)
                project.sync(locked=lock_text is not None)
            except (ProjectError, ValueError) as e:
                shutil.rmtree(path, ignore_errors=True)
                raise BuildError(str(e)) from e
            except BaseException:
                shutil.rmtree(path, ignore_errors=True)
                raise
            return Venv(n, path)

    def resolve(
        self,
        steps: Sequence[InstallStep],
        *,
        python_version: str | None = None,
        on_event: UvCallback | None = None,
    ) -> Resolution:
        """What :meth:`build` would install for ``steps``, without building:
        the project is written and locked in a scratch folder next to the
        venvs (so the lock's relative paths fit a venv folder), which is
        removed afterwards. No venv is touched. ``python_version`` defaults
        to this interpreter's, as :meth:`build` uses it. Raises
        :class:`BuildError` when the steps do not resolve, or when a build
        holds the lock."""
        try:
            lock = self.build_lock()
        except AlreadyRunning as e:
            raise BuildError(str(e)) from e
        with lock:
            path = self.path / f".resolve-{secrets.token_hex(4)}"
            try:
                pyproject = build_pyproject(f"{self.slug}-venv", steps)
                pyproject.project.requires_python = _requires_python(python_version or platform.python_version())
                project = UVProject.create(path, pyproject, on_event=on_event)
                project.lock()
                return Resolution(locked_packages(project), project.lock_path.read_text(encoding="utf-8"))
            except (ProjectError, ValueError, OSError) as e:
                raise BuildError(str(e)) from e
            finally:
                shutil.rmtree(path, ignore_errors=True)

    # -- locks -------------------------------------------------------------------------

    def _acquire(self, name: str, what: str) -> _HeldLock:
        self.path.mkdir(parents=True, exist_ok=True)
        lock = FileLock(self.path / name, thread_local=False)  # may be released from another thread
        try:
            lock.acquire(timeout=0)
        except Timeout as e:
            raise AlreadyRunning(f"{what} for {self.slug} on {self.org.url}") from e
        return _HeldLock(lock)

    def instance_lock(self) -> _HeldLock:
        """Take the single-instance lock; raises :class:`AlreadyRunning`."""
        return self._acquire("instance.lock", "a client is already running")

    def build_lock(self) -> _HeldLock:
        return self._acquire("build.lock", "a build is already running")

    def launch_lock(self, timeout: float = 0) -> _HeldLock:
        """Held by a launcher from its "already running?" check until the
        client is ready or has failed, so two launchers (or a launcher and a
        client restart) never start the same chain at once. Waits up to
        ``timeout`` seconds; raises :class:`LaunchInProgress`."""
        self.path.mkdir(parents=True, exist_ok=True)
        lock = FileLock(self.path / "launch.lock", thread_local=False)
        try:
            lock.acquire(timeout=timeout)
        except Timeout as e:
            raise LaunchInProgress(f"another launch of {self.slug} for {self.org.url} is in progress") from e
        return _HeldLock(lock)

    def _hold_for_removal(self) -> list[_HeldLock]:
        """The launch, instance and build locks, so nothing starts or builds
        while the chain is deleted. Raises :class:`LaunchInProgress` or
        :class:`AlreadyRunning`, holding nothing."""
        held: list[_HeldLock] = []
        try:
            held.append(self.launch_lock())
            held.append(self.instance_lock())
            held.append(self.build_lock())
        except BaseException:
            for lock in held:
                lock.release()
            raise
        return held

    def is_running(self) -> bool:
        try:
            held = self.instance_lock()
        except AlreadyRunning:
            return True
        held.release()
        return False

    # -- ready signal ------------------------------------------------------------------

    @property
    def _instance_file(self) -> Path:
        return self.path / "instance.json"

    def clear_instance(self) -> None:
        self._instance_file.unlink(missing_ok=True)

    def report_ready(
        self,
        pid: int,
        n: int | None,
        version: str,
        url: str | None = None,
        *,
        port: int | None = None,
        link_secret: str | None = None,
    ) -> InstanceInfo:
        info = InstanceInfo(
            pid=pid, n=n, client_version=version, started_at=_now(), url=url, port=port, link_secret=link_secret
        )
        write_json(self._instance_file, asdict(info))
        return info

    def read_instance(self) -> InstanceInfo | None:
        """``None`` while there is no (or no complete) ready signal."""
        try:
            data = read_json(self._instance_file)
        except ValueError:
            return None
        return None if data is None else InstanceInfo.from_json(data)

    def stop(self, timeout: float = 10.0) -> bool:
        """Stop the running client: SIGTERM, then SIGKILL after ``timeout``.
        ``False`` when no client is running. Only the pid of a client that
        holds ``instance.lock`` and reported ready is signalled. Raises
        :class:`NoSuchProcess` when a client holds the lock but its pid is
        unknown (not ready yet), or it did not exit."""
        if not self.is_running():
            return False
        try:
            info = self.read_instance()
        except ValueError:
            info = None
        if info is None:
            raise NoSuchProcess(f"{self.slug} for {self.org.url} is starting: its pid is not known yet")
        from tgzr.edge.home_manager.process import stop_process

        if not stop_process(info.pid, timeout):
            raise NoSuchProcess(f"{self.slug} for {self.org.url} (pid {info.pid}) did not exit")
        return True

    def request_link(self, timeout: float = 5.0) -> str:
        """Ask the running client for a new one-time link to its UI.
        Raises :class:`NoLink`."""
        try:
            info = self.read_instance()
        except ValueError as e:
            raise NoLink(str(e)) from e
        if info is None or info.port is None or not info.link_secret:
            raise NoLink(f"{self.slug} for {self.org.url} gives no link (not ready, or a client without one)")
        req = urllib.request.Request(
            f"http://127.0.0.1:{info.port}{LINK_PATH}", headers={"Authorization": f"Bearer {info.link_secret}"}
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - loopback only
                url = json.loads(r.read().decode()).get("url")
        except (OSError, ValueError) as e:
            raise NoLink(f"{self.slug} for {self.org.url} did not give a link: {e}") from e
        if not isinstance(url, str) or not url.startswith(f"http://127.0.0.1:{info.port}/"):
            raise NoLink(f"{self.slug} for {self.org.url} gave an unexpected link")
        return url

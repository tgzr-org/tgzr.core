"""Module installation and upgrades through uv (spec: Installation and upgrades).

The org project directory holds ``pyproject.toml`` and ``uv.lock`` (every
module and dependency pinned, with hashes for registry packages). An install
or upgrade:

1. snapshots ``pyproject.toml``/``uv.lock``;
2. backs up the database;
3. ``uv add`` (through :class:`UVProject`) resolves the WHOLE set together;
   a conflict fails here, with uv's message, and nothing changes;
4. each module is pinned to its publisher's main index (``trusted_publishers``) when it was
   locked from another one, for example an index inheriting it (:func:`pin`);
5. ``tgzr.orgs.org modules check`` loads every module in a fresh process (trust
   allowlist, provenance, org API compatibility); on failure the snapshot is
   restored and the environment re-synced;
6. ``tgzr.orgs.org migrate`` runs migrations and rebuilds the projections the
   module marks as affected; on failure the project files are restored and
   the operator is pointed at the backup.

Downgrades are refused by ``migrate``; restore the backup instead.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import tomlkit
from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name
from tgzr.libs.package_management import ProjectError, UvCallback, UvNotFound, UVProject, uv_executable
from tgzr.orgs.org.backup import backup
from tgzr.orgs.org.settings import OrgSettings

ORG_CLI = "tgzr.orgs.org"


class InstallError(Exception):
    pass


@dataclass
class InstallReport:
    backup: Path | None = None
    log: list[str] = field(default_factory=list)


def _project(settings: OrgSettings, on_event: UvCallback | None) -> UVProject:
    try:
        uv_executable()
    except UvNotFound as e:
        raise InstallError("uv is required to manage modules (https://docs.astral.sh/uv/)") from e
    project = UVProject(Path(settings.project_dir).resolve(), on_event=on_event)
    if not project.exists():
        raise InstallError(f"{project.path} is not an org project (no pyproject.toml); run 'tgzr.orgs.org init'")
    return project


def _org(project: UVProject, *args: str) -> tuple[bool, str]:
    """Run an org CLI command in a fresh process of the project's
    environment, as it is (no sync): ``(ok, output)``."""
    res = project.run([ORG_CLI, *args], check=False)
    if res.ok:
        return True, res.stdout.strip()
    return False, (res.stderr or res.stdout).strip()


def _package_name(requirement: str) -> str | None:
    try:
        return Requirement(requirement).name
    except InvalidRequirement:
        return None  # a path or URL


def with_org_extra(requirement: str) -> str:
    """``acme.tickets>=1.2`` -> ``acme.tickets[org]>=1.2`` (api.md: the org installs
    ``<name>[org]``; the base install of a module package is its contract only).
    Paths and URLs are returned unchanged: a local checkout is installed editable
    and the org already provides what its ``[org]`` extra would add."""
    try:
        req = Requirement(requirement)
    except InvalidRequirement:
        return requirement
    if req.url:
        return requirement
    req.extras = set(req.extras) | {"org"}
    return str(req)


def is_local(requirement: str) -> bool:
    """A path to a local checkout, not a package of an index."""
    return Path(requirement).expanduser().is_dir()


def install(
    settings: OrgSettings,
    requirements: str | Sequence[str],
    *,
    upgrade: bool = False,
    index: str | None = None,
    do_backup: bool = True,
    on_event: UvCallback | None = None,
) -> InstallReport:
    """Install (or, with ``upgrade``, upgrade) ``requirements`` in the org
    project, together: one backup, one resolution, all or nothing. ``on_event``
    gets every line uv writes, as it writes it."""
    wanted = [requirements] if isinstance(requirements, str) else list(requirements)
    if not wanted:
        raise InstallError("nothing to install: give a requirement")
    local = [is_local(r) for r in wanted]
    if any(local) and not all(local):
        raise InstallError("install local folders and packages from an index separately")
    project = _project(settings, on_event)
    report = InstallReport()
    snap = project.snapshot()

    if do_backup and (settings.db_backend != "sqlite" or Path(settings.sqlite_path).exists()):
        report.backup = backup(settings)
        report.log.append(f"database backed up to {report.backup}")

    names = [name for r in wanted if (name := _package_name(r))] if upgrade else []
    wanted = [with_org_extra(r) for r in wanted]
    try:
        project.add(
            wanted,
            # Local module checkouts (development, allow_local_modules) are
            # added editable, like the tgzr.orgs.org and tgzr.orgs.connect
            # sources that 'init --editable-packages-dir' writes (D43): a
            # non-editable path for a directory another source already names
            # editable would conflict ("conflicting URLs for package").
            editable=all(local),
            index=index,
            upgrade_packages=names,
        )
    except ProjectError as e:
        snap.restore()
        raise InstallError(f"dependency resolution failed, nothing was installed:\n{_uv_message(e)}") from e
    report.log.append(f"resolved and installed {', '.join(wanted)}")
    try:
        report.log += _pin_publishers(project)
    except (InstallError, ProjectError) as e:
        snap.restore()
        raise InstallError(
            f"pinning the modules to their publishers' indexes failed, nothing was installed:\n{e}"
        ) from e

    ok, out = _org(project, "modules", "check")
    if not ok:
        snap.restore()
        raise InstallError(f"module refused, installation rolled back:\n{out}")
    report.log.append(out)

    ok, out = _org(project, "migrate")
    if not ok:
        snap.restore()
        raise InstallError(
            "migration failed; project files were restored. The database may be partially "
            f"migrated: restore the backup {report.backup}.\n{out}"
        )
    report.log.append(out)
    return report


def pin(settings: OrgSettings, *, on_event: UvCallback | None = None) -> InstallReport:
    """``modules pin``: pin every module locked from another index than its publisher's main
    one to that index, re-lock, then check. Nothing changes when it fails."""
    project = _project(settings, on_event)
    report = InstallReport()
    snap = project.snapshot()
    try:
        pinned = _pin_publishers(project)
    except (InstallError, ProjectError) as e:
        snap.restore()
        raise InstallError(f"pinning failed, nothing changed:\n{e}") from e
    if not pinned:
        report.log.append("every module comes from its publisher's main index")
        return report
    report.log += pinned
    ok, out = _org(project, "modules", "check")
    if not ok:
        snap.restore()
        raise InstallError(f"modules refused after pinning, rolled back:\n{out}")
    report.log.append(out)
    return report


def _norm(url: str) -> str:
    return url.rstrip("/")


def _index_name(indexes: Any, url: str, publisher: str) -> str:
    """The name of the project's index at ``url``, adding it (``explicit``: used only by the
    packages pinned to it) when the project has none."""
    for ix in indexes:
        if _norm(str(ix.get("url", ""))) == _norm(url):
            if not ix.get("name"):
                ix["name"] = f"publisher-{publisher}"
            return str(ix["name"])
    taken = {str(ix.get("name")) for ix in indexes}
    name, n = f"publisher-{publisher}", 2
    while name in taken:
        name, n = f"publisher-{publisher}-{n}", n + 1
    entry = tomlkit.table()
    entry["name"], entry["url"], entry["explicit"] = name, url, True
    indexes.append(entry)
    return name


def needs_pin(registry: str | None, indexes: list[str]) -> bool:
    """A module locked from ``registry`` that is not its publisher's main index (``indexes[0]``),
    even when the publisher allows that index too (an index inheriting the main one)."""
    return bool(registry and indexes) and _norm(registry or "") != _norm(indexes[0])


def _pin_publishers(project: UVProject) -> list[str]:
    """Pin each module locked from another index than its publisher's main one to that main
    index (``[tool.uv.sources]``), then lock and sync. Lines for the report."""
    ok, out = _org(project, "modules", "sources")
    if not ok:
        raise InstallError(f"cannot list the modules' sources:\n{out}")
    rows = json.loads(next((ln for ln in reversed(out.splitlines()) if ln.strip()), "[]"))
    wrong = [r for r in rows if needs_pin(r["registry"], r["indexes"])]
    if not wrong:
        return []
    doc = tomlkit.parse(project.pyproject_path.read_text(encoding="utf-8"))
    tool = doc.setdefault("tool", tomlkit.table())
    uv = tool.setdefault("uv", tomlkit.table())
    if "index" not in uv:
        uv["index"] = tomlkit.aot()
    if "sources" not in uv:
        uv["sources"] = tomlkit.table()
    indexes, sources = uv["index"], uv["sources"]
    lines = []
    for r in wrong:
        url = r["indexes"][0]
        name = _index_name(indexes, url, r["publisher"])
        dist = canonicalize_name(r["dist"])
        for key in [k for k in list(sources.keys()) if canonicalize_name(k) == dist]:
            del sources[key]
        source = tomlkit.inline_table()
        source["index"] = name
        sources[dist] = source
        lines.append(
            f"pinned {r['dist']} ({r['namespace']}, publisher {r['publisher']}) to {url} (was {r['registry']})"
        )
    project.pyproject_path.write_text(tomlkit.dumps(doc), encoding="utf-8")
    project.lock()
    project.sync()
    return lines


def uninstall(
    settings: OrgSettings,
    namespace: str,
    distribution: str,
    *,
    on_event: UvCallback | None = None,
) -> InstallReport:
    """Drop the module's projections (events stay in the log forever), then
    remove its package."""
    project = _project(settings, on_event)
    report = InstallReport()
    ok, out = _org(project, "modules", "drop", namespace)
    if not ok:
        raise InstallError(out)
    report.log.append(f"dropped projections of {namespace}")
    snap = project.snapshot()
    try:
        project.remove([distribution])
    except ProjectError as e:
        snap.restore()
        raise InstallError(_uv_message(e)) from e
    report.log.append(f"removed {distribution}")
    return report


def _uv_message(e: ProjectError) -> str:
    """uv's own error lines, without ProjectError's "uv add failed:" prefix."""
    return e.result.error_message() if e.result is not None else str(e)

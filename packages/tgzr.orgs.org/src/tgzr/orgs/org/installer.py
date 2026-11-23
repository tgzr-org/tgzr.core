"""Module installation and upgrades through uv (spec: Installation and upgrades).

The org project directory holds ``pyproject.toml`` and ``uv.lock`` (every
module and dependency pinned, with hashes for registry packages). An install
or upgrade:

1. snapshots ``pyproject.toml``/``uv.lock``;
2. backs up the database;
3. ``uv add`` (through :class:`UVProject`) resolves the WHOLE set together;
   a conflict fails here, with uv's message, and nothing changes;
4. ``tgzr.orgs.org modules check`` loads every module in a fresh process (trust
   allowlist, provenance, org API compatibility); on failure the snapshot is
   restored and the environment re-synced;
5. ``tgzr.orgs.org migrate`` runs migrations and rebuilds the projections the
   module marks as affected; on failure the project files are restored and
   the operator is pointed at the backup.

Downgrades are refused by ``migrate``; restore the backup instead.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement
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


def install(
    settings: OrgSettings,
    requirement: str,
    *,
    upgrade: bool = False,
    index: str | None = None,
    do_backup: bool = True,
    on_event: UvCallback | None = None,
) -> InstallReport:
    """Install (or, with ``upgrade``, upgrade) ``requirement`` in the org
    project. ``on_event`` gets every line uv writes, as it writes it."""
    project = _project(settings, on_event)
    report = InstallReport()
    snap = project.snapshot()

    if do_backup and (settings.db_backend != "sqlite" or Path(settings.sqlite_path).exists()):
        report.backup = backup(settings)
        report.log.append(f"database backed up to {report.backup}")

    name = _package_name(requirement) if upgrade else None
    requirement = with_org_extra(requirement)
    try:
        project.add(
            [requirement],
            # Local module checkouts (development, allow_local_modules) are
            # added editable, like the tgzr.orgs.org and tgzr.orgs.connect
            # sources that 'init --editable-packages-dir' writes (D43): a
            # non-editable path for a directory another source already names
            # editable would conflict ("conflicting URLs for package").
            editable=Path(requirement).expanduser().is_dir(),
            index=index,
            upgrade_packages=[name] if name else (),
        )
    except ProjectError as e:
        snap.restore()
        raise InstallError(f"dependency resolution failed, nothing was installed:\n{_uv_message(e)}") from e
    report.log.append(f"resolved and installed {requirement}")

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

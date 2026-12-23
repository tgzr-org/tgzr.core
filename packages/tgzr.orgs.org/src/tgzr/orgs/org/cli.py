"""``tgzr.orgs.org`` command line (spec: CLI).

Run inside the org project directory (or pass ``--project-dir``); settings
come from ``.env``, ``TGZR_ORG_*`` variables and ``secrets/``.
"""

from __future__ import annotations

import json
import logging
import os
import secrets as pysecrets
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import click
from tgzr.orgs.org.crypto import generate_master_key
from tgzr.orgs.org.settings import OIDC_SCOPES, OrgSettings, load_settings


def _settings() -> OrgSettings:
    return load_settings(project_dir=Path.cwd())


def _org(**kw):
    from tgzr.orgs.org.org import Org

    return Org(_settings(), **kw)


def _installed_registry(settings: OrgSettings):
    """The modules the org would load: its built-in ones and the installed ones, checked as
    the org checks them (an installed module may require a built-in one, as status requires
    entities)."""
    from tgzr.orgs.org.builtin import BUILTIN_MODULES
    from tgzr.orgs.org.modules.loader import build_registry

    return build_registry(settings, builtins=BUILTIN_MODULES)


@click.group()
@click.option("--project-dir", type=click.Path(file_okay=False, path_type=Path), envvar="TGZR_ORG_PROJECT_DIR")
@click.option("-v", "--verbose", is_flag=True)
def main(project_dir: Path | None, verbose: bool) -> None:
    """Operate a tgzr org."""
    logging.basicConfig(level=logging.INFO if verbose else logging.WARNING)
    if project_dir:
        os.chdir(project_dir)


# -- init ------------------------------------------------------------------------

# The org's own packages, listed directly in an org project so that path and
# index sources apply to them (D43): tgzr.orgs.org and its sibling dependencies.
ORG_PACKAGES = ("tgzr.orgs.org", "tgzr.orgs.connect", "tgzr.libs.nice", "tgzr.libs.package_management")


def _wheel_distributions(folder: Path, exclude: tuple[str, ...] = ()) -> list[str]:
    """The tgzr distributions with a wheel in ``folder`` (dotted names), but ``exclude``."""
    skip = {e.replace(".", "_").replace("-", "_") for e in exclude}
    names = {w.name.split("-")[0] for w in folder.glob("tgzr_*.whl")}
    return [n.replace("_", ".") for n in sorted(names - skip)]


PYPROJECT_TEMPLATE = """\
# The org's Python environment (spec: Installation and upgrades, D43).
# This is a deployment folder, not a package: the file lists what to install
# and where from. Manage modules with 'tgzr.orgs.org modules install/uninstall'
# (backup, trust check, migrations, rollback) rather than by hand.
[project]
name = "{slug}-org"
version = "0.0.0"
requires-python = ">=3.12"
dependencies = [
    "{org}",
    "tgzr.orgs.connect",
    "tgzr.libs.nice",
    "tgzr.libs.package_management",
{extra_dependencies}]

[tool.uv]
package = false
{sources}{indexes}"""

ENV_TEMPLATE = """\
# tgzr.orgs.org settings. Secrets go in ./secrets/<name> (one file per setting).
TGZR_ORG_NAME={organization}
TGZR_ORG_DB_BACKEND={db}
TGZR_ORG_SQLITE_PATH=data/org.sqlite
# TGZR_ORG_PG_HOST=...  TGZR_ORG_PG_DBNAME=...  (password: secrets/pg_password)
TGZR_ORG_OIDC_ISSUER={issuer}
# Must equal the 'aud' of access tokens; use a value unique to this org (e.g. its public URL).
TGZR_ORG_OIDC_AUDIENCE={audience}
# Public OIDC client desktop apps sign in with (authorization code + PKCE).
TGZR_ORG_OIDC_CLIENT_ID={client_id}
# Clients request the scopes openid offline_access email profile (fixed): the
# provider must release email, email_verified and name for them.
# Members (D52): org admins invite people by email (admin UI, Members page, or
# 'tgzr.orgs.org members invite'); their first sign-in with that email, verified
# by the identity provider, makes them members. This email is invited as
# 'admin' (built in, grants everything) while the org has no members:
{admin_email_line}
# Seed roles -> permissions. They apply until roles are managed in the org
# (admin UI, Roles page); from then on the org's stored roles apply:
# TGZR_ORG_ROLE_PERMISSIONS={{"member": ["directory:read", "tasks:*"]}}
# Admin UI at /adminui (needs 'tgzr.orgs.org[admin-ui]', see 'init --admin-ui'; register
# <org URL>/adminui/callback as a redirect URI of the OIDC client):
{admin_ui_line}
# TGZR_ORG_PUBLIC_URL=https://org.example

# -- Blobs: files the org stores for modules (image attachments...) ----------
# Off by default (none): uploads are refused and modules turn off the features
# that keep files. Pick one backend below and restart the org.
# TGZR_ORG_BLOB_STORE=none
# TGZR_ORG_MAX_BLOB_BYTES=5242880  (5 MB, the default)
# Behind a reverse proxy, allow bodies this large (nginx: client_max_body_size 5m).

# -- Blobs on the org's disk (local) -------------------------------------------
# TGZR_ORG_BLOB_STORE=local
# TGZR_ORG_BLOB_DIR=data/blobs
# Back this folder up with data/.

# -- Blobs in an S3-compatible bucket (s3: AWS, MinIO, Ceph, Wasabi...) --------
# Needs the 'tgzr.orgs.org[s3]' extra (see 'init --s3').
# Required:
# TGZR_ORG_BLOB_STORE=s3
# TGZR_ORG_BLOB_S3_BUCKET=my-org-blobs
# TGZR_ORG_BLOB_S3_ACCESS_KEY_ID=...
# The secret access key goes in the file secrets/blob_s3_secret_access_key
# (its only content), never in this file.
# Optional:
# TGZR_ORG_BLOB_S3_ENDPOINT_URL=https://s3.example.com  (leave out for AWS)
# TGZR_ORG_BLOB_S3_REGION=eu-west-3  (leave out for the service's default)
# TGZR_ORG_BLOB_S3_KEY_PREFIX=tgzr  (blobs go under tgzr/ in a shared bucket)
# TGZR_ORG_BLOB_DIR=data/blobs  (with s3, only uploads in progress: tmp/)
# The bucket is not in the org's backups: turn on its versioning or use the
# service's own backup tools.
"""


@main.command()
@click.argument("directory", type=click.Path(file_okay=False, path_type=Path))
@click.option("--organization", required=True, help="Organization name.")
@click.option("--db", type=click.Choice(["sqlite", "postgres"]), default="sqlite")
@click.option("--issuer", default=None, help="OIDC issuer (default: the platform's).")
@click.option("--audience", default="tgzr.orgs.org", help="Expected 'aud' of access tokens (unique per org).")
@click.option("--client-id", default="tgzr.edge.home", help="Public OIDC client used by desktop apps.")
@click.option(
    "--admin-ui", is_flag=True, help="Install tgzr.orgs.org[admin-ui] (the browser admin UI) instead of tgzr.orgs.org."
)
@click.option(
    "--s3",
    is_flag=True,
    help="Also install the tgzr.orgs.org[s3] extra, needed to keep blobs in an S3 bucket (BLOB_STORE=s3).",
)
@click.option(
    "--editable-packages-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    help="Development: install tgzr.orgs.org and tgzr.orgs.connect editable from this folder of package checkouts "
    "(add modules from it with 'modules install DIR/<module>'). Implies --allow-local-modules.",
)
@click.option(
    "--wheels-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    help="Install tgzr.orgs.org and tgzr.orgs.connect from the wheels in this folder (pinned to it, as a flat index), "
    "e.g. the Docker image's /opt/wheels.",
)
@click.option(
    "--org-index",
    help="Install everything from this package index instead of PyPI (its default index), with the org's own "
    "packages pinned to it, e.g. https://pi.alpha.tgzr.net/tgzr/beta.",
)
@click.option("--org-version", help="Pin tgzr.orgs.org to this version (tgzr.orgs.org==VERSION).")
@click.option("--index", "indexes", multiple=True, help="Extra package index URL (repeatable).")
@click.option(
    "--allow-local-modules/--no-allow-local-modules",
    default=None,
    help="Accept modules from local paths (development only). Default: on with --editable-packages-dir, else off.",
)
@click.option("--admin-email", help="Invited as the org's first admin (TGZR_ORG_ADMIN_EMAIL).")
@click.option("--no-sync", is_flag=True, help="Do not create the environment now.")
def init(
    directory: Path,
    organization: str,
    db: str,
    issuer: str | None,
    audience: str,
    client_id: str,
    admin_email: str | None,
    admin_ui: bool,
    s3: bool,
    editable_packages_dir: Path | None,
    wheels_dir: Path | None,
    org_index: str | None,
    org_version: str | None,
    indexes: tuple[str, ...],
    allow_local_modules: bool | None,
    no_sync: bool,
) -> None:
    """Create an org project: environment, settings, secrets, data directory.

    The project depends on tgzr.orgs.org (with the extras asked for: admin-ui, s3) and
    tgzr.orgs.connect; add modules afterwards with 'tgzr.orgs.org modules install'.
    """
    from tgzr.orgs.org.settings import PLATFORM_ISSUER

    if editable_packages_dir and wheels_dir:
        raise click.ClickException("use either --editable-packages-dir or --wheels-dir, not both")
    if org_index and (editable_packages_dir or wheels_dir):
        raise click.ClickException("--org-index can't be combined with --wheels-dir or --editable-packages-dir")
    sources = ""
    wheels_index = ""
    extra: list[str] = []  # more of the org's own packages, listed directly so their source applies
    if wheels_dir:
        # An explicit index: only the packages that name it come from there, so
        # a same-named package on another index can never take their place.
        wheels = wheels_dir.resolve()
        for package in ORG_PACKAGES:
            # wheel filenames carry the normalised name (tgzr_orgs_org-0.2.0-...)
            if not any(wheels.glob(f"{package.replace('.', '_')}-*.whl")):
                raise click.ClickException(f"{wheels_dir} has no {package} wheel")
        wheels_index = (
            f'\n[[tool.uv.index]]\nname = "org-wheels"\nurl = "{wheels.as_posix()}"\nformat = "flat"\nexplicit = true\n'
        )
        # Every tgzr wheel there comes from there too: tgzr.orgs.org's own workspace
        # dependencies (tgzr.libs.telemetry...) are on no other index for a dev build.
        extra = _wheel_distributions(wheels, exclude=ORG_PACKAGES)
        sources = "\n[tool.uv.sources]\n" + "".join(
            f'"{p}" = {{ index = "org-wheels" }}\n' for p in (*ORG_PACKAGES, *extra)
        )
    if org_index:
        # The default index (replaces PyPI), and the org's own packages are
        # pinned to it, so an extra --index can never provide them.
        wheels_index = f'\n[[tool.uv.index]]\nname = "org-packages"\nurl = "{org_index}"\ndefault = true\n'
        sources = "\n[tool.uv.sources]\n" + "".join(f'"{p}" = {{ index = "org-packages" }}\n' for p in ORG_PACKAGES)
    if editable_packages_dir:
        # Path sources only apply to the project's direct dependencies, which is
        # one reason the sibling packages (ORG_PACKAGES) are listed directly (D43).
        lines = []
        for package in ORG_PACKAGES:
            checkout = (editable_packages_dir / package).resolve()
            if not (checkout / "pyproject.toml").is_file():
                raise click.ClickException(f"{editable_packages_dir} has no {package} checkout ({checkout})")
            try:
                rel = Path(os.path.relpath(checkout, directory.resolve())).as_posix()
            except ValueError:  # Windows: another drive, no relative path
                rel = checkout.as_posix()
            lines.append(f'"{package}" = {{ path = "{rel}", editable = true }}\n')
        sources = "\n[tool.uv.sources]\n" + "".join(lines)
    if allow_local_modules is None:
        allow_local_modules = editable_packages_dir is not None
    directory.mkdir(parents=True, exist_ok=True)
    if (directory / "pyproject.toml").exists():
        raise click.ClickException(f"{directory} already contains an org project")
    slug = "".join(c if c.isalnum() else "-" for c in organization.lower()).strip("-") or "organization"
    idx = wheels_index + "".join(
        f'\n[[tool.uv.index]]\nname = "index{i}"\nurl = "{u}"\n' for i, u in enumerate(indexes)
    )
    # Sorted, as packaging writes them: pin-org-version then rewrites only the version.
    extras = ",".join(e for e, on in (("admin-ui", admin_ui), ("s3", s3)) if on)
    org = f"tgzr.orgs.org[{extras}]" if extras else "tgzr.orgs.org"
    if org_version:
        org += f"=={org_version}"
    (directory / "pyproject.toml").write_text(
        PYPROJECT_TEMPLATE.format(
            slug=slug,
            org=org,
            sources=sources,
            indexes=idx,
            extra_dependencies="".join(f'    "{p}",\n' for p in extra),
        )
    )
    (directory / ".env").write_text(
        ENV_TEMPLATE.format(
            organization=organization,
            db=db,
            issuer=issuer or PLATFORM_ISSUER,
            audience=audience,
            client_id=client_id,
            admin_email_line=f"TGZR_ORG_ADMIN_EMAIL={admin_email.strip()}"
            if admin_email
            else "# TGZR_ORG_ADMIN_EMAIL=you@example.com",
            admin_ui_line="TGZR_ORG_ADMIN_UI=true" if admin_ui else "# TGZR_ORG_ADMIN_UI=true",
        )
    )
    if allow_local_modules:
        with open(directory / ".env", "a") as f:
            f.write("# Development only: accept modules from local paths.\nTGZR_ORG_ALLOW_LOCAL_MODULES=true\n")
    secrets = directory / "secrets"
    secrets.mkdir(mode=0o700, exist_ok=True)
    mk = secrets / "master_key"
    mk.write_text(generate_master_key())
    os.chmod(mk, stat.S_IRUSR | stat.S_IWUSR)
    ss = secrets / "admin_ui_storage_secret"  # signs the admin UI's session cookie
    ss.write_text(pysecrets.token_urlsafe(32))
    os.chmod(ss, stat.S_IRUSR | stat.S_IWUSR)
    (directory / "data").mkdir(exist_ok=True)
    (directory / ".gitignore").write_text("secrets/\ndata/\nbackups/\n.venv/\n.tgzr/\n")
    click.echo(f"Created org project in {directory}")
    if not no_sync:
        res = subprocess.run(["uv", "sync", "--project", str(directory)], capture_output=True, text=True)
        if res.returncode != 0:
            raise click.ClickException(res.stderr)
        click.echo("Environment ready. Next: cd into it and run 'uv run tgzr.orgs.org migrate'.")


@main.command("pin-org-version")
@click.argument("directory", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.argument("version")
def pin_org_version(directory: Path, version: str) -> None:
    """Pin the org project's tgzr.orgs.org dependency to VERSION.

    Prints "OLD -> VERSION" when the pin changed and nothing when it was already
    there. Then run 'uv lock --upgrade-package' for the org's packages, 'uv sync'
    and 'migrate' (the Docker entrypoint does this when the image's version changes).
    """
    import tomllib

    from packaging.requirements import InvalidRequirement, Requirement
    from packaging.specifiers import SpecifierSet

    path = directory / "pyproject.toml"
    if not path.is_file():
        raise click.ClickException(f"{directory} has no org project (pyproject.toml)")
    text = path.read_text()
    for dep in tomllib.loads(text).get("project", {}).get("dependencies", []):
        try:
            req = Requirement(dep)
        except InvalidRequirement:
            continue
        if req.name == "tgzr.orgs.org":
            break
    else:
        raise click.ClickException(f"{path} has no tgzr.orgs.org dependency")
    old = str(req.specifier) or "(unpinned)"
    req.specifier = SpecifierSet(f"=={version}")
    if dep == str(req):
        return
    quoted = [f'"{dep}"', f"'{dep}'"]
    if sum(text.count(q) for q in quoted) != 1:
        raise click.ClickException(f"can't find a single {dep!r} entry to rewrite in {path}")
    for q in quoted:
        text = text.replace(q, f'"{req}"')
    path.write_text(text)
    click.echo(f"{old} -> =={version}")


# -- schema / run --------------------------------------------------------------------


@main.command()
def migrate() -> None:
    """Apply core and module migrations (and module upgrades)."""
    org = _org()
    try:
        for line in org.migrate() or ["up to date"]:
            click.echo(line)
    finally:
        org.close()


IS_WINDOWS = os.name == "nt"
WINDOWS_SUPERVISOR_WARNING = (
    "WARNING: on Windows, installing, upgrading and uninstalling modules from the admin UI or the API "
    "is implemented for development orgs but is not production ready (the supervisor watches for "
    "requests instead of receiving a signal). Run production orgs on Linux (Docker or systemd), "
    "or use 'tgzr.orgs.org run --no-supervisor' and the 'modules' CLI commands."
)


def _refuse_pending_migrations(org) -> None:
    """Stop with one clear line instead of a traceback from the app's startup."""
    pending = org.pending_migrations()
    if pending:
        org.close()
        raise click.ClickException(f"pending migrations for: {', '.join(pending)}. Run 'tgzr.orgs.org migrate' first.")


def _serve(host: str | None, port: int | None) -> None:
    import uvicorn
    from tgzr.libs.telemetry import setup_telemetry
    from tgzr.orgs.org.access_log import log_config
    from tgzr.orgs.org.api.app import create_app

    org = _org()
    _refuse_pending_migrations(org)
    # Traces, metrics, logs (V3-D28): exported only when OTEL_EXPORTER_OTLP_ENDPOINT is set.
    org.telemetry = setup_telemetry("tgzr.org", org_url=org.settings.public_url)
    app = create_app(org)
    config = uvicorn.Config(
        app,
        host=host or org.settings.host,
        port=port or org.settings.port,
        proxy_headers=True,
        server_header=False,
        # A backstop: the event streams end by themselves when the org stops (below).
        timeout_graceful_shutdown=int(org.settings.shutdown_timeout) or None,
        log_config=log_config(),  # without the successful health checks
    )
    server = uvicorn.Server(config)
    handle_exit = server.handle_exit

    def stop(sig: int, frame: object) -> None:
        org.stopping.set()  # the event streams end at their next wake-up (within a second)
        handle_exit(sig, frame)

    server.handle_exit = stop  # type: ignore[method-assign]
    try:
        server.run()
    except KeyboardInterrupt:
        # uvicorn re-raises the Ctrl+C it handled once the stop is complete: a clean end.
        pass


@main.command()
@click.option("--host", default=None)
@click.option("--port", type=int, default=None)
@click.option(
    "--no-supervisor",
    is_flag=True,
    help="Serve in this process. Module changes from the admin UI then need the CLI instead (D47).",
)
@click.pass_context
def run(ctx: click.Context, host: str | None, port: int | None, no_supervisor: bool) -> None:
    """Serve the org (HTTP, SSE). TLS is terminated by the reverse proxy.

    The org runs as a child of a small supervisor process, which applies the
    module changes requested from the admin UI (stop, install, start, D47)."""
    if no_supervisor:
        _serve(host, port)
        return
    if IS_WINDOWS:
        click.echo(WINDOWS_SUPERVISOR_WARNING, err=True)
    from tgzr.orgs.org.module_ops import ModuleOp, apply
    from tgzr.orgs.org.supervisor import run_supervised

    argv = [sys.executable, "-m", "tgzr.orgs.org"]
    if ctx.parent and ctx.parent.params.get("verbose"):
        argv.append("-v")
    argv.append("serve")
    if host:
        argv += ["--host", host]
    if port:
        argv += ["--port", str(port)]

    def apply_op(op: ModuleOp):
        # Fresh settings: an earlier change may have edited the project.
        return apply(_settings(), op)

    ctx.exit(run_supervised(argv, Path.cwd(), apply_op))


@main.command(hidden=True)
@click.option("--host", default=None)
@click.option("--port", type=int, default=None)
def serve(host: str | None, port: int | None) -> None:
    """Serve the org in this process (the supervisor's child)."""
    _serve(host, port)


@main.command()
def openapi() -> None:
    """Print the OpenAPI document (used to generate the client SDK)."""
    import tempfile

    from tgzr.orgs.org.api.app import create_app
    from tgzr.orgs.org.org import Org

    # The schema depends only on the installed modules: use a throwaway database.
    with tempfile.TemporaryDirectory() as tmp:
        settings = _settings().model_copy(
            update={"db_backend": "sqlite", "sqlite_path": str(Path(tmp) / "openapi.sqlite")}
        )
        org = Org(settings)
        try:
            click.echo(json.dumps(create_app(org, manage_lifecycle=False).openapi(), indent=2))
        finally:
            org.close()


@main.command("backup")
@click.option("--output", type=click.Path(dir_okay=False, path_type=Path))
def backup_cmd(output: Path | None) -> None:
    """Back up the org database."""
    from tgzr.orgs.org.backup import backup

    click.echo(str(backup(_settings(), output)))


# -- modules -----------------------------------------------------------------------


@main.group()
def modules() -> None:
    """Installed modules."""


@modules.command("list")
def modules_list() -> None:
    org = _org()
    try:
        for lm in org.registry.modules.values():
            m = lm.module
            click.echo(f"{m.namespace:16} {m.version:10} {m.publisher:12} {lm.distribution or '-':24} {lm.source}")
    finally:
        org.close()


@modules.command("check")
def modules_check() -> None:
    """Load every installed module and run the trust and compatibility checks."""
    from tgzr.orgs.org.modules.loader import ModuleLoadError

    try:
        reg = _installed_registry(_settings())
    except ModuleLoadError as e:
        raise click.ClickException(str(e)) from e
    installed = [f"{n} {lm.module.version}" for n, lm in reg.modules.items() if lm.source != "core"]
    click.echo("modules ok: " + (", ".join(installed) or "none"))


@modules.command("install")
@click.argument("requirement")
@click.option("--upgrade", is_flag=True, help="Upgrade an installed module.")
@click.option("--index", default=None, help="Package index URL for this requirement.")
def modules_install(requirement: str, upgrade: bool, index: str | None) -> None:
    """Install or upgrade a module (backup, resolve, check, migrate)."""
    from tgzr.orgs.org.installer import InstallError, install

    try:
        report = install(_settings(), requirement, upgrade=upgrade, index=index)
    except InstallError as e:
        raise click.ClickException(str(e)) from e
    for line in report.log:
        click.echo(line)


@modules.command("pin")
def modules_pin() -> None:
    """Pin each module to its publisher's main index (trusted_publishers): a module locked from
    another index (one inheriting it, for example) is re-locked from that one, then checked."""
    from tgzr.orgs.org.installer import InstallError, pin

    try:
        for line in pin(_settings()).log:
            click.echo(line)
    except InstallError as e:
        raise click.ClickException(str(e)) from e


@modules.command("sources", hidden=True)
def modules_sources() -> None:
    """JSON: each installed module's distribution, publisher, locked index and allowed indexes."""
    import json

    from tgzr.orgs.org.modules.loader import module_sources

    click.echo(json.dumps(module_sources(_settings())))


@modules.command("uninstall")
@click.argument("namespace")
def modules_uninstall(namespace: str) -> None:
    """Drop a module's projections and remove its package. Its events stay."""
    from tgzr.orgs.org.installer import InstallError, uninstall

    org = _org()
    try:
        lm = org.registry.modules.get(namespace)
        if lm is None or lm.distribution is None:
            raise click.ClickException(f"module {namespace!r} is not installed from a package")
        dist = lm.distribution
    finally:
        org.close()
    try:
        for line in uninstall(_settings(), namespace, dist).log:
            click.echo(line)
    except InstallError as e:
        raise click.ClickException(str(e)) from e


@modules.command("drop", hidden=True)
@click.argument("namespace")
def modules_drop(namespace: str) -> None:
    org = _org()
    try:
        lm = org.registry.modules.get(namespace)
        org.drop_module(namespace, lm.module.migrations if lm else None)
    finally:
        org.close()


# -- projections / data protection ---------------------------------------------------------


@main.group()
def projections() -> None:
    """Projections."""


@projections.command("rebuild")
@click.argument("names", nargs=-1)
@click.option("--all", "all_", is_flag=True)
def projections_rebuild(names: tuple[str, ...], all_: bool) -> None:
    """Empty projection tables and replay the log."""
    org = _org()
    try:
        targets = list(org.projections.runners) if all_ else list(names)
        if not targets:
            raise click.UsageError("name projections or pass --all")
        for n in targets:
            if n not in org.projections.runners:
                raise click.ClickException(f"unknown projection {n!r}")
            org.projections.get(n).rebuild()
            click.echo(f"rebuilt {n}")
    finally:
        org.close()


# -- followers (V3-D6) -------------------------------------------------------------


@main.group()
def followers() -> None:
    """Projections, reactions and internal readers of the log: status, dead letters, admin actions."""


def _admin_actor() -> str:
    return f"cli|{os.environ.get('USERNAME') or os.environ.get('USER') or 'admin'}"


@followers.command("list")
def followers_list() -> None:
    """Every follower: kind, position, lag, status, last error."""
    org = _org()
    try:
        org.followers.setup()
        org.store.notifier.refresh()
        for name, st in sorted(org.followers.status().items()):
            err = f"  {st['last_error']}" if st["last_error"] else ""
            click.echo(f"{name:50} {st['kind']:10} pos={st['position']:<8} lag={st['lag']:<6} {st['status']}{err}")
        click.echo(f"dead letters waiting: {org.followers.dead_letter_count()}")
    finally:
        org.close()


@followers.command("dead-letters")
@click.option("--all", "all_", is_flag=True, help="Also resolved and skipped ones.")
@click.option("--follower", default=None)
def followers_dead_letters(all_: bool, follower: str | None) -> None:
    """Parked events (reactions' failures, skipped events)."""
    org = _org()
    try:
        for dl in org.followers.dead_letters(state=None if all_ else "parked", follower=follower):
            click.echo(f"#{dl.id} {dl.state:8} {dl.follower} position={dl.position} attempts={dl.attempts}: {dl.error}")
    finally:
        org.close()


@followers.command("retry")
@click.argument("dead_letter_id", type=int)
def followers_retry(dead_letter_id: int) -> None:
    """Re-run a parked event (idempotent: a double retry is harmless)."""
    org = _org()
    try:
        org.followers.setup()
        org.followers.retry(dead_letter_id, by=_admin_actor())
        click.echo(f"dead letter #{dead_letter_id} retried and resolved")
    finally:
        org.close()


@followers.command("resolve")
@click.argument("dead_letter_id", type=int)
def followers_resolve(dead_letter_id: int) -> None:
    """Mark a dead letter as handled by hand."""
    org = _org()
    try:
        org.followers.resolve(dead_letter_id, by=_admin_actor())
        click.echo(f"dead letter #{dead_letter_id} resolved")
    finally:
        org.close()


@followers.command("skip")
@click.argument("name")
def followers_skip(name: str) -> None:
    """Park the event a halted follower is stuck on, and resume it."""
    org = _org()
    try:
        org.followers.setup()
        dl = org.followers.skip(name, by=_admin_actor())
        click.echo(f"{name}: skipped (dead letter #{dl}); it resumes on the next start of the org")
    finally:
        org.close()


@followers.command("resume")
@click.argument("name")
def followers_resume(name: str) -> None:
    """Let a halted follower try again (after a fix)."""
    org = _org()
    try:
        org.followers.setup()
        org.followers.resume(name)
        click.echo(f"{name}: resumed")
    finally:
        org.close()


@followers.command("rebuild")
@click.argument("name")
def followers_rebuild(name: str) -> None:
    """Empty a projection's tables and replay the log (D14)."""
    org = _org()
    try:
        org.followers.setup()
        org.followers.rebuild(name)
        click.echo(f"rebuilt {name}")
    finally:
        org.close()


# -- event schemas (V3-D8) ------------------------------------------------------------


@main.group()
def schemas() -> None:
    """Event JSON Schemas: export them into a module package, check them (CI)."""


@schemas.command("export")
@click.argument("modules", nargs=-1)
def schemas_export(modules: tuple[str, ...]) -> None:
    """Write the current schemas of MODULES (namespaces or package import names;
    default: every installed module and the builtins) next to their code."""
    from tgzr.orgs.org.event_schemas import export_module, find_modules

    try:
        found = find_modules(modules)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    for m in found:
        for path in export_module(m):
            click.echo(f"wrote {path}")
    click.echo(f"ok: {len(found)} modules")


@schemas.command("check")
@click.argument("modules", nargs=-1)
def schemas_check(modules: tuple[str, ...]) -> None:
    """Fail when a committed schema is missing, stale or changed incompatibly."""
    from tgzr.orgs.org.event_schemas import check_module, find_modules

    try:
        found = find_modules(modules)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    problems = [p for m in found for p in check_module(m)]
    for p in problems:
        click.echo(p, err=True)
    if problems:
        raise click.ClickException(f"{len(problems)} schema problems")
    click.echo(f"ok: {len(found)} modules, schemas present and compatible")


@main.group()
def subjects() -> None:
    """Personal data subjects."""


@subjects.command("erase")
@click.argument("subject_id")
@click.confirmation_option(prompt="Erase this person's data permanently?")
def subjects_erase(subject_id: str) -> None:
    """Crypto-shred a person's personal data and rebuild affected projections."""
    org = _org()
    try:
        click.echo(json.dumps(org.erase_subject(subject_id)))
    finally:
        org.close()


@main.group()
def services() -> None:
    """Service principals (V3-D12): reactors and integrations authenticating
    with client credentials at the org's IdP. Acts as the org itself."""


def _service_cmd(command: str, service_id: str | None, payload: dict | None = None) -> str:
    from tgzr.orgs.org.auth import system_principal
    from tgzr.orgs.org.bus import UnknownCommand
    from tgzr.orgs.org.modules import CommandRejected

    org = _org()
    try:
        try:
            res = org.commands.execute(system_principal("cli"), "org.Service", command, payload or {}, service_id)
        except (CommandRejected, UnknownCommand) as e:
            raise click.ClickException(str(e)) from None
        except Exception as e:  # AggregateNotFound, ...
            raise click.ClickException(f"{type(e).__name__}: {e}") from None
        return res.aggregate_id
    finally:
        org.close()


@services.command("create")
@click.argument("name")
@click.option("--role", "roles", multiple=True, help="Role granted to the service (repeatable).")
@click.option("--description", default="")
@click.option(
    "--idp-client",
    is_flag=True,
    help="Deprecated (V3-D12): authenticate with a client of the org's IdP instead of a credential issued by the org.",
)
@click.option("--client-id", default=None, help="With --idp-client: the IdP client's id (manual IdP adapter).")
@click.option(
    "--subject", default=None, help="With --idp-client: the client's token 'sub' when it is not the client id."
)
def services_create(
    name: str, roles: tuple[str, ...], description: str, idp_client: bool, client_id: str | None, subject: str | None
) -> None:
    """Register a service. By default the org issues its credential (V3-D55): a client id and a
    secret shown once, exchanged at the org's POST /services/token. Nothing is configured in the IdP."""
    settings = _settings()
    if not idp_client:
        from tgzr.orgs.org.service_tokens import ORG_ISSUER, hash_secret, new_client_id, new_secret

        cid, secret = new_client_id(), new_secret()
        payload = {
            "name": name,
            "description": description,
            "issuer": ORG_ISSUER,
            "client_id": cid,
            "roles": list(roles),
        }
        sid = _service_cmd("register", None, payload)
        _service_cmd("issue_credential", sid, {"secret_hash": hash_secret(secret)})
        click.echo(f"service {sid} registered, with a credential issued by the org")
        click.echo(f"client id: {cid}")
        click.echo("client secret (shown once, store it where the service runs):")
        click.echo(secret)
        click.echo(
            "Reactors read TGZR_REACTOR_CLIENT_ID and TGZR_REACTOR_CLIENT_SECRET; the token endpoint is "
            "<org>/services/token (client credentials)."
        )
        return
    from tgzr.orgs.org.idp import IdpAdapterError, ManualStepRequired, load_adapter

    adapter = load_adapter(settings)
    try:
        client = adapter.create_client(name, settings.oidc_audience, client_id)
    except ManualStepRequired as e:
        raise click.ClickException(e.instructions) from None
    except IdpAdapterError as e:
        raise click.ClickException(str(e)) from None
    sid = _service_cmd(
        "register",
        None,
        {
            "name": name,
            "description": description,
            "issuer": settings.oidc_issuer,
            "client_id": client.client_id,
            "subject": subject or client.subject,
            "roles": list(roles),
        },
    )
    click.echo(f"service {sid} registered: client {client.client_id} of {settings.oidc_issuer} (deprecated, V3-D55)")
    if client.client_secret is not None:
        click.echo("client secret (shown once, store it where the service runs):")
        click.echo(client.client_secret.get_secret_value())


@main.group()
def reactors() -> None:
    """Reactors that run for this org (headless-and-farm.md "Running reactors"): their
    declarations, health and service definitions. Acts as the org itself."""


@reactors.command("declare")
@click.argument("name")
@click.option("--package", required=True, help="The reactor's distribution.")
@click.option("--version", default="", help="The version to run (default: the newest).")
@click.option("--publisher", required=True, help="One of the org's accepted publishers.")
@click.option("--service", "service_id", required=True, help="The service it acts as ('services list').")
@click.option("--placement", type=click.Choice(["lan", "org", "external"]), default="external")
@click.option("--script", default="", help="Its console script (default: the package name).")
def reactors_declare(
    name: str, package: str, version: str, publisher: str, service_id: str, placement: str, script: str
) -> None:
    """Declare a reactor (packages of accepted publishers only)."""
    from tgzr.orgs.org.auth import system_principal
    from tgzr.orgs.org.modules import CommandRejected

    org = _org()
    try:
        payload = {
            "name": name,
            "package": package,
            "version": version,
            "publisher": publisher,
            "service_id": service_id,
            "placement": placement,
            "script": script,
        }
        try:
            rid = org.commands.execute(system_principal("cli"), "org.Reactor", "declare", payload).aggregate_id
        except CommandRejected as e:
            raise click.ClickException(str(e)) from None
    finally:
        org.close()
    click.echo(f"reactor {name} declared ({rid}); write its service definition with 'reactors export {name}'")


def _reactor_rows(org: Any) -> list[Any]:
    from tgzr.orgs.contract import NoParams
    from tgzr.orgs.org.auth import system_principal
    from tgzr.orgs.org.builtin.reactors import REACTORS_PROJECTION

    org.projections.get(REACTORS_PROJECTION).catch_up()
    return list(org.queries.run(system_principal("cli"), "org", "reactors", NoParams()))


@reactors.command("list")
def reactors_list() -> None:
    """The declared reactors and their health."""
    org = _org()
    try:
        rows = _reactor_rows(org)
    finally:
        org.close()
    if not rows:
        click.echo("no reactors")
    for r in rows:
        health = (
            "never seen"
            if r.seen_at is None
            else ("online" if r.online else f"offline since {r.seen_at:%Y-%m-%d %H:%M}")
        )
        behind = f", {r.behind} events behind" if r.behind else ""
        click.echo(f"{r.name}  {r.package} {r.version or '(newest)'}  {r.placement}  {health}{behind}")


@reactors.command("remove")
@click.argument("name")
def reactors_remove(name: str) -> None:
    """Remove a reactor's declaration (its heartbeats are then refused)."""
    from tgzr.orgs.org.auth import system_principal

    org = _org()
    try:
        row = next((r for r in _reactor_rows(org) if r.name == name), None)
        if row is None:
            raise click.ClickException(f"no reactor {name}")
        org.commands.execute(system_principal("cli"), "org.Reactor", "remove", {}, row.id)
    finally:
        org.close()
    click.echo(f"reactor {name} removed")


@reactors.command("supervise")
@click.option("--workdir", type=click.Path(path_type=Path), default=Path("data/reactors"), show_default=True)
@click.option("--org-url", default=None, help="The org's URL as reactors reach it (default: PUBLIC_URL).")
@click.option("--index", default="", help="The package index to install reactors from (default: uv's).")
@click.option("--every", type=float, default=5.0, show_default=True, help="Seconds between two checks.")
def reactors_supervise(workdir: Path, org_url: str | None, index: str, every: float) -> None:
    """Run the reactors declared placement: org, next to the org (V3-D55): the org mints their
    tokens itself and hands them over in a file; no secret exists. Runs until SIGTERM or Ctrl-C."""
    import signal
    import threading

    from sqlalchemy import select
    from tgzr.orgs.connect.supervisor import Supervised, Supervisor
    from tgzr.orgs.org.builtin.reactors import org_reactors

    org = _org()
    url = org_url or org.settings.public_url
    if not url:
        org.close()
        raise click.ClickException("give --org-url (the org has no PUBLIC_URL)")

    def rows() -> list[Any]:
        with org.read_engine.connect() as conn:
            return list(
                conn.execute(
                    select(org_reactors).where(org_reactors.c.state == "declared", org_reactors.c.placement == "org")
                )
            )

    def list_reactors() -> list[Supervised]:
        org.service_book.refresh()
        return [
            Supervised(r.name, r.package, r.version, r.script) for r in rows() if org.service_book.by_id(r.service_id)
        ]

    def mint(name: str) -> tuple[str, float]:
        row = next(r for r in rows() if r.name == name)
        token, _ = org.service_tokens.issue(row.service_id, app=f"reactor:{name}@org", reactor=name, host="org")
        return token, org.service_tokens.ttl

    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    click.echo(f"supervising the reactors declared placement: org (in {workdir}); Ctrl-C stops them")
    try:
        Supervisor(url, list_reactors, mint, workdir, index=index).run(stop, every=every)
    except KeyboardInterrupt:
        pass
    finally:
        org.close()


@reactors.command("export")
@click.argument("name")
@click.option("--format", "fmt", type=click.Choice(["compose", "systemd", "winsw"]), required=True)
@click.option("--org-url", default=None, help="The org's URL as the reactor reaches it (default: PUBLIC_URL).")
@click.option("--index", default="", help="The package index to install it from (default: uv's).")
def reactors_export(name: str, fmt: str, org_url: str | None, index: str) -> None:
    """Write a service definition running the reactor (compose, systemd or WinSW)."""
    from tgzr.orgs.org.builtin.services import org_services
    from tgzr.orgs.org.reactor_exports import ReactorRun, export

    org = _org()
    try:
        row = next((r for r in _reactor_rows(org) if r.name == name), None)
        if row is None:
            raise click.ClickException(f"no reactor {name}")
        from sqlalchemy import select

        with org.read_engine.connect() as conn:
            svc = conn.execute(select(org_services.c.client_id).where(org_services.c.id == row.service_id)).first()
        url = org_url or org.settings.public_url
        if not url:
            raise click.ClickException("give --org-url (the org has no PUBLIC_URL)")
    finally:
        org.close()
    run = ReactorRun(
        name=row.name,
        package=row.package,
        version=row.version,
        org_url=url,
        client_id=svc.client_id if svc else "",
        script=row.script,
        index=index,
    )
    click.echo(export(run, fmt), nl=False)


@services.command("list")
@click.option("--all", "all_", is_flag=True, help="Include removed services.")
def services_list(all_: bool) -> None:
    """Registered services (never secrets: the org does not keep them)."""
    from sqlalchemy import select
    from tgzr.orgs.org.builtin.services import SERVICES_PROJECTION, org_services

    org = _org()
    try:
        org.projections.get(SERVICES_PROJECTION).catch_up()
        with org.read_engine.connect() as conn:
            rows = conn.execute(select(org_services).order_by(org_services.c.name)).all()
    finally:
        org.close()
    rows = [r for r in rows if all_ or r.state == "active"]
    if not rows:
        click.echo("no services")
        return
    for r in rows:
        click.echo(f"{r.id}  {r.state:8} {r.name:24} client={r.client_id} roles={','.join(r.roles) or '-'}")


@services.command("set-roles")
@click.argument("service_id")
@click.argument("roles", nargs=-1)
def services_set_roles(service_id: str, roles: tuple[str, ...]) -> None:
    """Replace a service's roles."""
    _service_cmd("set_roles", service_id, {"roles": list(roles)})
    click.echo(f"service {service_id}: roles {', '.join(roles) or '(none)'}")


@services.command("rotate")
@click.argument("service_id")
@click.option("--client-id", default=None, help="IdP clients only: the client id after rotation (default: unchanged).")
def services_rotate(service_id: str, client_id: str | None) -> None:
    """A new secret: issued by the org (V3-D55; the old one stops working at once), or rotated
    through the IdP adapter for a deprecated IdP client."""
    from sqlalchemy import select
    from tgzr.orgs.org.builtin.services import org_services
    from tgzr.orgs.org.service_tokens import ORG_ISSUER, hash_secret, new_secret

    org = _org()
    try:
        org.catch_up()
        with org.read_engine.connect() as conn:
            row = conn.execute(select(org_services).where(org_services.c.id == service_id)).first()
    finally:
        org.close()
    if row is None:
        raise click.ClickException(f"no service {service_id}")
    if row.issuer == ORG_ISSUER:
        secret = new_secret()
        _service_cmd("issue_credential", service_id, {"secret_hash": hash_secret(secret)})
        click.echo(f"service {service_id}: new secret for client {row.client_id} (shown once):")
        click.echo(secret)
        return
    from tgzr.orgs.org.idp import IdpAdapterError, ManualStepRequired, load_adapter

    adapter = load_adapter(_settings())
    new = None
    try:
        client = adapter.rotate_secret(row.client_id)
        client_id = client_id or client.client_id
        new = client.client_secret
    except ManualStepRequired as e:
        click.echo(e.instructions)
    except IdpAdapterError as e:
        raise click.ClickException(str(e)) from None
    _service_cmd("rotate", service_id, {"client_id": client_id or row.client_id})
    click.echo(f"service {service_id}: rotation recorded")
    if new is not None:
        click.echo("new client secret (shown once):")
        click.echo(new.get_secret_value())


@services.command("remove")
@click.argument("service_id")
def services_remove(service_id: str) -> None:
    """Refuse the service's tokens from now on, and delete its IdP client."""
    from sqlalchemy import select
    from tgzr.orgs.org.builtin.services import org_services
    from tgzr.orgs.org.idp import IdpAdapterError, load_adapter

    _service_cmd("remove", service_id, {})
    org = _org()
    try:
        org.catch_up()
        with org.read_engine.connect() as conn:
            row = conn.execute(select(org_services).where(org_services.c.id == service_id)).first()
    finally:
        org.close()
    click.echo(f"service {service_id} removed: its tokens are refused")
    from tgzr.orgs.org.service_tokens import ORG_ISSUER

    if row is not None and row.issuer != ORG_ISSUER:
        try:
            load_adapter(_settings()).delete_client(row.client_id)
        except IdpAdapterError as e:
            click.echo(f"warning: the IdP client {row.client_id} was not deleted: {e}", err=True)


@main.group()
def members() -> None:
    """Org members (D52). Acts as the org itself: the recovery path when no
    admin can sign in."""


def _member_cmd(command: str, member_id: str | None, payload: dict | None = None) -> str:
    from tgzr.orgs.org.auth import system_principal
    from tgzr.orgs.org.bus import UnknownCommand
    from tgzr.orgs.org.modules import CommandRejected

    org = _org()
    try:
        try:
            res = org.commands.execute(system_principal("cli"), "org.Member", command, payload or {}, member_id)
        except (CommandRejected, UnknownCommand) as e:
            raise click.ClickException(str(e)) from None
        except Exception as e:  # AggregateNotFound, ...
            raise click.ClickException(f"{type(e).__name__}: {e}") from None
        return res.aggregate_id
    finally:
        org.close()


@members.command("list")
@click.option("--all", "all_", is_flag=True, help="Include removed members.")
def members_list(all_: bool) -> None:
    """Members and invitations."""
    from tgzr.orgs.org.builtin.members import _member_rows

    org = _org()
    try:
        org.projections.get("org.members").catch_up()
        with org.read_engine.connect() as conn:
            rows = _member_rows(conn, include_removed=all_)
    finally:
        org.close()
    if not rows:
        click.echo("no members")
        return
    for m in rows:
        ident = f"{m.issuer}|{m.subject}" if m.issuer else "-"
        click.echo(f"{m.id}  {m.state:9} {m.email or '(erased)':32} {','.join(m.roles) or '-':20} {ident}")


@members.command("invite")
@click.argument("email")
@click.option("--role", "roles", multiple=True, required=True, help="Org role; repeatable ('admin' grants everything).")
def members_invite(email: str, roles: tuple[str, ...]) -> None:
    """Invite EMAIL; their first sign-in with it (verified) activates the membership."""
    click.echo(
        f"invited {email.strip().lower()} as {_member_cmd('invite', None, {'email': email, 'roles': list(roles)})}"
    )


@members.command("set-roles")
@click.argument("member_id")
@click.option("--role", "roles", multiple=True, help="Org role; repeatable (none: no roles).")
def members_set_roles(member_id: str, roles: tuple[str, ...]) -> None:
    """Replace a member's roles."""
    _member_cmd("set_roles", member_id, {"roles": list(roles)})
    click.echo(f"{member_id}: roles {', '.join(roles) or '(none)'}")


@members.command("suspend")
@click.argument("member_id")
def members_suspend(member_id: str) -> None:
    """Refuse the member's requests until reactivated."""
    _member_cmd("suspend", member_id)
    click.echo(f"suspended {member_id}")


@members.command("reactivate")
@click.argument("member_id")
def members_reactivate(member_id: str) -> None:
    _member_cmd("reactivate", member_id)
    click.echo(f"reactivated {member_id}")


@members.command("remove")
@click.argument("member_id")
def members_remove(member_id: str) -> None:
    """End a membership, or cancel an invitation."""
    _member_cmd("remove", member_id)
    click.echo(f"removed {member_id}")


# -- sign-in (testing your identity provider setup) ------------------------------------


def _http():
    import httpx

    return httpx.Client(timeout=10)


def _open_org(settings: OrgSettings):
    """The org, for its authenticator: membership needs the database."""
    from tgzr.orgs.org.org import Org

    return Org(settings)


def _err(msg: str) -> None:
    click.echo(msg, err=True)


def _report_token(settings: OrgSettings, token: str) -> bool:
    """Explain a token the way the org sees it. Returns True if accepted."""
    import datetime as dt

    import jwt
    from tgzr.orgs.org.auth import PERM_EVENTS_READ, PERM_SUBJECTS_ERASE, AuthError, NotAMember

    try:
        claims = jwt.decode(token, options={"verify_signature": False})
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as e:
        _err(f"Not a JWT: {e}. The org needs JWT access tokens (configure your provider to issue them).")
        return False
    exp = claims.get("exp")
    left = f" (in {int(exp - dt.datetime.now(dt.UTC).timestamp())} s)" if isinstance(exp, (int, float)) else ""
    _err("Token claims:")
    for k in ("iss", "aud", "sub", "azp", "client_id", "scope", "scp", "email", "email_verified", "name"):
        if k in claims:
            _err(f"  {k:10} {claims[k]}")
    _err(f"  {'exp':10} {exp}{left}")
    _err(f"  {'alg/kid':10} {header.get('alg')} / {header.get('kid')}")
    _err("Org expects:")
    _err(f"  {'iss':10} {settings.oidc_issuer}")
    _err(f"  {'aud':10} {settings.oidc_audience}")
    try:
        org = _open_org(settings)
    except Exception as e:
        _err(f"Could not open the org (run this in the org project, after 'migrate'): {e}")
        return False
    try:
        auth = org.authenticator
        try:
            principal = auth.authenticate(token)
        except AuthError as e:
            _err(f"REJECTED by this org: {e}")
            return False
        except NotAMember as e:
            _err(f"Valid token, but NOT A MEMBER: {e}")
            try:
                info = auth.profile(token, claims)
                _err(
                    f"  email        {info.get('email', '(none)')}  verified: {info.get('email_verified', '(missing)')}"
                )
            except Exception as e2:  # UserInfo unreachable
                _err(f"  (could not read the email claims: {e2})")
            return False
        except Exception as e:  # discovery / JWKS fetch problems
            _err(f"Could not validate (issuer discovery or JWKS fetch failed): {e}")
            return False
        rec = org.member_book.by_identity(principal.issuer, principal.subject)
    finally:
        org.close()
    _err(f"ACCEPTED as {principal.actor} (app {principal.app or '-'})")
    if rec is not None:
        _err(f"  member       {rec.id} ({rec.email or 'erased'}, {rec.state})")
    _err(f"  roles        {', '.join(sorted(principal.roles)) or '(none)'}")
    try:
        reg = _installed_registry(settings)
        perms = sorted(
            {c.permission for c in reg.commands.values()}
            | {q.permission for q in reg.queries.values()}
            | {a.read_permission for a in reg.aggregates.values()}
            | {PERM_EVENTS_READ, PERM_SUBJECTS_ERASE}
        )
        _err("  permissions  (from the user's roles)")
        for perm in perms:
            _err(f"    {'yes' if principal.allows(perm) else ' no'}  {perm}")
    except Exception as e:  # modules not loadable here: still useful output above
        _err(f"  (could not list module permissions: {e})")
    return True


@main.command()
@click.option("--port", type=int, default=0, help="Fixed loopback redirect port (default: random free port).")
@click.option("--no-browser", is_flag=True, help="Only print the sign-in URL.")
@click.option("--timeout", type=float, default=300)
def login(port: int, no_browser: bool, timeout: float) -> None:
    """Sign in like a desktop app would (authorization code + PKCE, loopback
    redirect http://127.0.0.1:<port>/callback) and check the token against
    this org's settings. Prints the access token on stdout, details on stderr:

        TOKEN=$(tgzr.orgs.org login)
    """
    import webbrowser

    from tgzr.orgs.connect import LoginError, discover, native_login

    settings = _settings()
    http = _http()
    try:
        meta = discover(settings.oidc_issuer, http)
        tokens = native_login(
            meta=meta,
            client_id=settings.oidc_client_id,
            scopes=list(OIDC_SCOPES),
            audience=settings.oidc_audience,
            http=http,
            open_browser=(lambda _url: None) if no_browser else (lambda url: webbrowser.open(url)),
            timeout=timeout,
            redirect_port=port,
            on_url=lambda url: _err(f"Sign in at:\n  {url}\n(waiting for the redirect to 127.0.0.1...)"),
        )
    except LoginError as e:
        raise click.ClickException(f"sign-in failed: {e}") from e
    except Exception as e:
        raise click.ClickException(f"sign-in failed ({settings.oidc_issuer}): {e}") from e
    ok = _report_token(settings, tokens.access_token)
    click.echo(tokens.access_token)
    if not ok:
        sys.exit(1)


@main.command("check-token")
@click.argument("token")
def check_token(token: str) -> None:
    """Explain whether this org accepts TOKEN, and with which permissions."""
    if not _report_token(_settings(), token.strip()):
        sys.exit(1)


# -- module authoring ------------------------------------------------------------------


@main.command("new-migration")
@click.argument("versions_dir", type=click.Path(file_okay=False, path_type=Path))
@click.argument("namespace")
@click.option("-m", "--message", required=True)
def new_migration(versions_dir: Path, namespace: str, message: str) -> None:
    """(Module authors) create an empty Alembic revision in VERSIONS_DIR."""
    from tgzr.orgs.org import migrations

    migrations.new_revision(versions_dir, namespace, message)


if __name__ == "__main__":
    sys.exit(main())

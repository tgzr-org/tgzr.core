"""CLI: init, migrate, modules list, projections rebuild, backup, openapi."""

from __future__ import annotations

import json
import os
import socket
import stat
import tomllib
from pathlib import Path

import httpx
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.tasks.server
import tgzr.orgs.org.cli as cli_mod
from click.testing import CliRunner
from org_conftest import FakeProvider, RoutingTransport
from tgzr.orgs.org.cli import ORG_PACKAGES, main
from tgzr.orgs.org.org import Org
from tgzr.orgs.org.settings import load_settings

REPO = Path(__file__).resolve().parents[1]
# The folder holding the package checkouts (tgzr.orgs.org, tgzr.orgs.connect, ...), D42/D43.
PACKAGES = Path(os.environ.get("TGZR_PACKAGES_DIR", REPO.parent))


def test_cli_lifecycle_sqlite(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # restored after the test (the CLI chdirs)
    for k in [k for k in __import__("os").environ if k.startswith("TGZR_ORG_")]:
        monkeypatch.delenv(k)
    runner = CliRunner()
    proj = tmp_path / "acme"
    r = runner.invoke(
        main, ["init", str(proj), "--organization", "Acme Inc", "--editable-packages-dir", str(PACKAGES), "--no-sync"]
    )
    assert r.exit_code == 0, r.output
    pyproject = (proj / "pyproject.toml").read_text()
    assert '"tgzr.orgs.org",' in pyproject and '"tgzr.orgs.connect",' in pyproject
    # The path is relative, or absolute when Windows puts tmp on another drive.
    assert '"tgzr.orgs.org" = { path = "' in pyproject and "editable = true" in pyproject
    assert "TGZR_ORG_ALLOW_LOCAL_MODULES=true" in (proj / ".env").read_text()  # implied by the packages dir
    mk = proj / "secrets" / "master_key"
    if os.name != "nt":  # POSIX modes; Windows relies on the profile's ACL
        assert stat.S_IMODE(mk.stat().st_mode) == 0o600
    ss = proj / "secrets" / "admin_ui_storage_secret"  # admin UI session cookie (D38)
    assert len(ss.read_text()) >= 32
    if os.name != "nt":
        assert stat.S_IMODE(ss.stat().st_mode) == 0o600
    assert "TGZR_ORG_NAME=Acme Inc" in (proj / ".env").read_text()

    def cli(*args):
        res = runner.invoke(main, ["--project-dir", str(proj), *args], catch_exceptions=False)
        assert res.exit_code == 0, res.output
        return res.output

    # Secrets are picked up from secrets/<setting> (and the env var overrides).
    monkeypatch.chdir(proj)
    assert load_settings().master_key.get_secret_value() == mk.read_text()
    monkeypatch.setenv("TGZR_ORG_MASTER_KEY", "from-env")
    assert load_settings().master_key.get_secret_value() == "from-env"
    monkeypatch.delenv("TGZR_ORG_MASTER_KEY")

    out = cli("migrate")
    assert f"installed directory {tgzr.orgs.modules.directory.__version__}" in out
    assert f"installed tasks {tgzr.orgs.modules.tasks.__version__}" in out
    assert "up to date" in cli("migrate")
    listing = cli("modules", "list")
    assert "directory" in listing and "tasks" in listing
    assert "modules ok" in cli("modules", "check")
    assert "rebuilt tasks.board" in cli("projections", "rebuild", "--all")
    backup_file = Path(cli("backup").strip())
    assert backup_file.exists() and backup_file.stat().st_size > 0
    spec = json.loads(cli("openapi"))
    assert "/commands" in spec["paths"] and "/events/stream" in spec["paths"]


def test_modules_check_sees_the_builtin_modules(tmp_path, monkeypatch):
    """An installed module may require a built-in one (status requires entities): the org loads
    them together, and so must 'modules check', which install and pin run (0.339.1 fix)."""
    import importlib.metadata

    import tgzr.orgs.org.modules.loader as loader

    def entry_points(**kw):
        eps = importlib.metadata.entry_points(**kw)
        if kw.get("group") == loader.ENTRY_POINT_GROUP:
            return [ep for ep in eps if ep.dist is not None and ep.dist.name == "tgzr.orgs.modules.status"]
        return eps

    monkeypatch.setattr(loader, "entry_points", entry_points)
    for k in [k for k in os.environ if k.startswith("TGZR_ORG_")]:
        monkeypatch.delenv(k)
    monkeypatch.setenv("TGZR_ORG_ALLOW_LOCAL_MODULES", "true")  # no uv.lock in this project
    monkeypatch.chdir(tmp_path)
    res = CliRunner().invoke(main, ["--project-dir", str(tmp_path), "modules", "check"])
    assert res.exit_code == 0, res.output
    assert res.output.startswith("modules ok: status ")
    assert "entities" not in res.output  # built-in modules are checked, not listed


# -- sign-in tooling ------------------------------------------------------------


def _project_with_issuer(tmp_path, monkeypatch):
    for k in [k for k in __import__("os").environ if k.startswith("TGZR_ORG_")]:
        monkeypatch.delenv(k)
    monkeypatch.chdir(tmp_path)
    proj = tmp_path / "acme"
    r = CliRunner().invoke(
        main,
        [
            "init",
            str(proj),
            "--organization",
            "Acme",
            "--editable-packages-dir",
            str(PACKAGES),
            "--no-sync",
            "--issuer",
            "https://issuer.test",
            "--audience",
            "tgzr.orgs.org",
            "--client-id",
            "acme-desktop",
            "--admin-email",
            "Alice@Test.Example",
        ],
    )
    assert r.exit_code == 0, r.output
    return proj


def _first_start(proj) -> None:
    """What the org's first start writes: the log marker and the access seed."""
    r = CliRunner().invoke(main, ["--project-dir", str(proj), "migrate"])
    assert r.exit_code == 0, r.output
    import os

    cwd = os.getcwd()
    os.chdir(proj)
    try:
        org = Org(load_settings())
        try:
            org.seed_access()
        finally:
            org.close()
    finally:
        os.chdir(cwd)


def test_init_writes_oidc_client_settings(tmp_path, monkeypatch):
    proj = _project_with_issuer(tmp_path, monkeypatch)
    env = (proj / ".env").read_text()
    assert "TGZR_ORG_OIDC_CLIENT_ID=acme-desktop" in env
    assert "ROLE_CLAIM" not in env and "ROLE_MAPPING" not in env
    assert "TGZR_ORG_ADMIN_EMAIL=Alice@Test.Example" in env
    assert "TGZR_ORG_OIDC_SCOPES" not in env
    monkeypatch.chdir(proj)
    s = load_settings()
    assert (s.oidc_issuer, s.oidc_audience, s.oidc_client_id) == (
        "https://issuer.test",
        "tgzr.orgs.org",
        "acme-desktop",
    )
    assert s.admin_email == "Alice@Test.Example"


def _wire_fake_provider(monkeypatch, issuer):
    provider = FakeProvider(issuer)
    monkeypatch.setattr(cli_mod, "_http", lambda: httpx.Client(transport=RoutingTransport(provider), timeout=10))

    def open_org(settings):
        n = Org(settings, jwks_fetch=issuer.jwks)
        n.migrate()
        n.bootstrap_admin()  # what 'run' does at start
        return n

    monkeypatch.setattr(cli_mod, "_open_org", open_org)
    monkeypatch.setattr("webbrowser.open", provider.browser)
    return provider


def test_login_signs_in_and_explains_the_token(tmp_path, monkeypatch, issuer):
    proj = _project_with_issuer(tmp_path, monkeypatch)
    _first_start(proj)
    provider = _wire_fake_provider(monkeypatch, issuer)
    seen = {}
    original = provider.browser

    def browser(url):
        seen["url"] = url
        original(url)

    monkeypatch.setattr("webbrowser.open", browser)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    r = CliRunner().invoke(main, ["--project-dir", str(proj), "login", "--port", str(port), "--timeout", "10"])
    assert r.exit_code == 0, r.output + r.stderr
    token = r.stdout.strip()
    assert token.count(".") == 2  # only the JWT on stdout
    assert f"redirect_uri=http%3A%2F%2F127.0.0.1%3A{port}%2Fcallback" in seen["url"]
    assert "client_id=acme-desktop" in seen["url"] and "code_challenge_method=S256" in seen["url"]
    # Only the org's fixed scopes; no per-module scopes (D37).
    assert "scope=openid+offline_access+email+profile&" in seen["url"]
    # The bootstrap admin's first sign-in activates the membership (D52).
    assert "ACCEPTED as https://issuer.test|alice" in r.stderr
    assert "groups       admins" in r.stderr
    assert "relations    admin, member" in r.stderr and "permissions  *" in r.stderr


def test_check_token_explains_rejections(tmp_path, monkeypatch, issuer):
    proj = _project_with_issuer(tmp_path, monkeypatch)
    _first_start(proj)
    _wire_fake_provider(monkeypatch, issuer)
    runner = CliRunner()
    bad = issuer.token(aud="someone-else")
    r = runner.invoke(main, ["--project-dir", str(proj), "check-token", bad])
    assert r.exit_code == 1
    assert "REJECTED by this org" in r.stderr and "audience" in r.stderr.lower()
    good = issuer.token(sub="bob")
    r = runner.invoke(main, ["--project-dir", str(proj), "check-token", good])
    assert r.exit_code == 1
    assert "NOT A MEMBER: bob@test.example is not a member" in r.stderr
    assert "email        bob@test.example  verified: True" in r.stderr
    r = runner.invoke(main, ["--project-dir", str(proj), "members", "invite", "bob@test.example", "--group", "staff"])
    assert r.exit_code == 0, r.output
    r = runner.invoke(main, ["--project-dir", str(proj), "check-token", good])
    assert r.exit_code == 0, r.stderr
    assert "groups       staff" in r.stderr and "relations    member  (on org:self)" in r.stderr
    assert "tasks:read" in r.stderr and "tasks:write" not in r.stderr


def test_members_cli(tmp_path, monkeypatch, issuer):
    """The recovery path (D52): manage members as the org itself."""
    proj = _project_with_issuer(tmp_path, monkeypatch)
    _wire_fake_provider(monkeypatch, issuer)
    runner = CliRunner()

    def cli(*args, ok=True):
        r = runner.invoke(main, ["--project-dir", str(proj), *args])
        assert (r.exit_code == 0) == ok, r.output
        return r.output

    cli("migrate")
    assert cli("members", "list") == "no members\n"
    out = cli("members", "invite", "Carol@Example.com", "--group", "admins")
    mid = out.split()[-1]
    assert out.startswith("invited carol@example.com as ")
    assert "already a member" in cli("members", "invite", "carol@example.com", ok=False)
    assert "invalid group" in cli("members", "invite", "dan@example.com", "--group", "no pe", ok=False)
    listed = cli("members", "list")
    assert mid in listed and "invited" in listed and "admins" in listed
    assert "not signed in yet" in cli("members", "suspend", mid, ok=False)
    cli("members", "remove", mid)
    assert cli("members", "list") == "no members\n"
    assert "removed" in cli("members", "list", "--all")
    assert "AggregateNotFound" in cli("members", "remove", "00000000-0000-0000-0000-000000000000", ok=False)


# -- init: dependencies and sources (D43) ---------------------------------------


def test_init_default_project_depends_on_org_and_connect(tmp_path):
    proj = tmp_path / "plain"
    r = CliRunner().invoke(main, ["init", str(proj), "--organization", "Plain", "--no-sync"])
    assert r.exit_code == 0, r.output
    pyproject = (proj / "pyproject.toml").read_text()
    assert '"tgzr.orgs.org",' in pyproject and '"tgzr.orgs.connect",' in pyproject
    # The platform index, never PyPI, with the org's own packages pinned to it.
    from tgzr.orgs.org.settings import PLATFORM_INDEX

    data = tomllib.loads(pyproject)
    assert data["tool"]["uv"]["index"] == [{"name": "org-packages", "url": PLATFORM_INDEX, "default": True}]
    assert data["tool"]["uv"]["sources"] == {p: {"index": "org-packages"} for p in ORG_PACKAGES}
    assert "ALLOW_LOCAL_MODULES" not in (proj / ".env").read_text()


def test_init_admin_ui_and_guard_override(tmp_path):
    proj = tmp_path / "ui"
    r = CliRunner().invoke(
        main,
        [
            "init",
            str(proj),
            "--organization",
            "UI",
            "--admin-ui",
            "--editable-packages-dir",
            str(PACKAGES),
            "--no-allow-local-modules",
            "--no-sync",
        ],
    )
    assert r.exit_code == 0, r.output
    pyproject = (proj / "pyproject.toml").read_text()
    assert '"tgzr.orgs.org[admin-ui]",' in pyproject and '"tgzr.orgs.connect" = { path = ' in pyproject
    env = (proj / ".env").read_text()
    assert "ALLOW_LOCAL_MODULES" not in env
    assert "\nTGZR_ORG_ADMIN_UI=true\n" in env  # --admin-ui also switches the UI on


def test_init_s3_extra_survives_pin_org_version(tmp_path):
    proj = tmp_path / "s3"
    args = ["init", str(proj), "--organization", "S3", "--admin-ui", "--s3", "--no-sync"]
    assert CliRunner().invoke(main, args).exit_code == 0
    deps = tomllib.loads((proj / "pyproject.toml").read_text())["project"]["dependencies"]
    assert deps[0] == "tgzr.orgs.org[admin-ui,s3]"
    r = CliRunner().invoke(main, ["pin-org-version", str(proj), "0.342"])
    assert r.exit_code == 0 and r.output.strip() == "(unpinned) -> ==0.342"
    deps = tomllib.loads((proj / "pyproject.toml").read_text())["project"]["dependencies"]
    assert deps[0] == "tgzr.orgs.org[admin-ui,s3]==0.342"
    alone = tmp_path / "s3only"
    assert CliRunner().invoke(main, ["init", str(alone), "--organization", "S3", "--s3", "--no-sync"]).exit_code == 0
    assert '"tgzr.orgs.org[s3]",' in (alone / "pyproject.toml").read_text()


def test_init_env_lists_the_blob_settings_commented(tmp_path):
    """Every blob setting is in .env, commented, one section per backend; --s3 only adds
    the extra, so a new org still starts with blobs off."""
    proj = tmp_path / "blobs"
    assert CliRunner().invoke(main, ["init", str(proj), "--organization", "B", "--s3", "--no-sync"]).exit_code == 0
    env = (proj / ".env").read_text()
    for section in ("# -- Blobs:", "# -- Blobs on the org's disk (local)", "# -- Blobs in an S3-compatible bucket"):
        assert section in env
    for name in (
        "BLOB_STORE=local",
        "BLOB_STORE=s3",
        "BLOB_DIR",
        "MAX_BLOB_BYTES",
        "BLOB_S3_BUCKET",
        "BLOB_S3_ACCESS_KEY_ID",
        "BLOB_S3_ENDPOINT_URL",
        "BLOB_S3_REGION",
        "BLOB_S3_KEY_PREFIX",
    ):
        assert f"# TGZR_ORG_{name}" in env
    assert "secrets/blob_s3_secret_access_key" in env
    assert not [ln for ln in env.splitlines() if ln.startswith("TGZR_ORG_BLOB") or ln.startswith("TGZR_ORG_MAX_BLOB")]


def test_init_without_admin_ui_leaves_it_off(tmp_path):
    proj = tmp_path / "noui"
    r = CliRunner().invoke(main, ["init", str(proj), "--organization", "NoUI", "--no-sync"])
    assert r.exit_code == 0, r.output
    assert "\nTGZR_ORG_ADMIN_UI=true\n" not in (proj / ".env").read_text()


def test_init_refuses_a_packages_dir_without_checkouts(tmp_path):
    proj = tmp_path / "bad"
    r = CliRunner().invoke(
        main, ["init", str(proj), "--organization", "Bad", "--editable-packages-dir", str(tmp_path), "--no-sync"]
    )
    assert r.exit_code != 0 and "has no tgzr.orgs.org checkout" in r.output
    assert not proj.exists()


def test_init_wheels_dir_pins_org_and_connect_to_it(tmp_path):
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    proj = tmp_path / "img"
    bad = CliRunner().invoke(
        main, ["init", str(proj), "--organization", "Img", "--wheels-dir", str(wheels), "--no-sync"]
    )
    assert bad.exit_code != 0 and "has no tgzr.orgs.org wheel" in bad.output
    for name in (
        "tgzr_orgs_org-0.1.0-py3-none-any.whl",
        "tgzr_orgs_connect-0.1.0-py3-none-any.whl",
        "tgzr_libs_nice-0.1.0-py3-none-any.whl",
        "tgzr_libs_package_management-0.1.0-py3-none-any.whl",
        "tgzr_libs_telemetry-0.1.0-py3-none-any.whl",  # one of tgzr.orgs.org's own dependencies
    ):
        (wheels / name).write_bytes(b"")
    r = CliRunner().invoke(main, ["init", str(proj), "--organization", "Img", "--wheels-dir", str(wheels), "--no-sync"])
    assert r.exit_code == 0, r.output
    pyproject = (proj / "pyproject.toml").read_text()
    assert f'url = "{wheels.resolve().as_posix()}"' in pyproject
    assert 'format = "flat"' in pyproject and "explicit = true" in pyproject
    assert '"tgzr.orgs.org" = { index = "org-wheels" }' in pyproject
    assert '"tgzr.orgs.connect" = { index = "org-wheels" }' in pyproject
    assert '"tgzr.libs.nice" = { index = "org-wheels" }' in pyproject
    assert '"tgzr.libs.package_management" = { index = "org-wheels" }' in pyproject
    # every tgzr wheel there is listed and pinned to it (the index is explicit)
    assert (
        '"tgzr.libs.telemetry" = { index = "org-wheels" }' in pyproject and '    "tgzr.libs.telemetry",\n' in pyproject
    )
    assert "ALLOW_LOCAL_MODULES" not in (proj / ".env").read_text()
    both = CliRunner().invoke(
        main,
        [
            "init",
            str(tmp_path / "x"),
            "--organization",
            "X",
            "--wheels-dir",
            str(wheels),
            "--editable-packages-dir",
            str(PACKAGES),
        ],
    )
    assert both.exit_code != 0 and "not both" in both.output


def test_init_org_index_makes_it_the_default_index_and_pins_org_packages(tmp_path):
    proj = tmp_path / "idx"
    url = "https://pi.example/tgzr/beta"
    r = CliRunner().invoke(
        main,
        [
            "init",
            str(proj),
            "--organization",
            "Idx",
            "--admin-ui",
            "--org-index",
            url,
            "--org-version",
            "0.101",
            "--no-sync",
        ],
    )
    assert r.exit_code == 0, r.output
    pyproject = (proj / "pyproject.toml").read_text()
    data = tomllib.loads(pyproject)
    assert "tgzr.orgs.org[admin-ui]==0.101" in data["project"]["dependencies"]
    assert data["tool"]["uv"]["index"] == [{"name": "org-packages", "url": url, "default": True}]
    assert data["tool"]["uv"]["sources"] == {p: {"index": "org-packages"} for p in ORG_PACKAGES}
    for other in (["--wheels-dir", str(tmp_path)], ["--editable-packages-dir", str(PACKAGES)]):
        bad = CliRunner().invoke(
            main, ["init", str(tmp_path / "x"), "--organization", "X", "--org-index", url, *other, "--no-sync"]
        )
        assert bad.exit_code != 0 and "--org-index can't be combined" in bad.output


def test_pin_org_version_rewrites_only_the_org_dependency(tmp_path):
    proj = tmp_path / "pin"
    assert (
        CliRunner().invoke(main, ["init", str(proj), "--organization", "Pin", "--admin-ui", "--no-sync"]).exit_code == 0
    )
    path = proj / "pyproject.toml"
    r = CliRunner().invoke(main, ["pin-org-version", str(proj), "0.101"])
    assert r.exit_code == 0 and r.output.strip() == "(unpinned) -> ==0.101"
    deps = tomllib.loads(path.read_text())["project"]["dependencies"]
    assert deps[0] == "tgzr.orgs.org[admin-ui]==0.101" and deps[1] == "tgzr.orgs.connect"
    before = path.read_text()
    again = CliRunner().invoke(main, ["pin-org-version", str(proj), "0.101"])
    assert again.exit_code == 0 and again.output == "" and path.read_text() == before
    up = CliRunner().invoke(main, ["pin-org-version", str(proj), "0.102"])
    assert up.output.strip() == "==0.101 -> ==0.102"
    assert "tgzr.orgs.org[admin-ui]==0.102" in tomllib.loads(path.read_text())["project"]["dependencies"]
    missing = CliRunner().invoke(main, ["pin-org-version", str(tmp_path), "0.1"])
    assert missing.exit_code != 0 and "has no org project" in missing.output


def test_run_refuses_pending_migrations_in_one_line(org_settings, issuer, first_party_modules, monkeypatch):
    """No uvicorn start-up traceback: the serving process checks first and
    names the modules ('run' supervises 'serve', which checks)."""
    import uvicorn

    monkeypatch.setattr(
        cli_mod, "_org", lambda **kw: Org(org_settings, modules=first_party_modules, jwks_fetch=issuer.jwks)
    )
    monkeypatch.setattr(uvicorn, "run", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("uvicorn started")))
    for args in (["run", "--no-supervisor"], ["serve"]):
        r = CliRunner().invoke(main, args)
        assert r.exit_code == 1, r.output
        assert "pending migrations for: core, " in r.stderr and "Run 'tgzr.orgs.org migrate' first." in r.stderr
        assert "Traceback" not in r.output + r.stderr


def test_run_says_which_version_it_is_first(org_settings, issuer, first_party_modules, monkeypatch):
    """Also when the org then refuses to start (here: pending migrations)."""
    from tgzr.orgs.org import CLIENT_API_VERSION, MODULE_API_VERSION, __version__

    monkeypatch.setattr(
        cli_mod, "_org", lambda **kw: Org(org_settings, modules=first_party_modules, jwks_fetch=issuer.jwks)
    )
    r = CliRunner().invoke(main, ["serve"])
    first, modules = r.stdout.splitlines()[:2]
    assert first == f"tgzr.orgs.org {__version__} (module API {MODULE_API_VERSION}, client API {CLIENT_API_VERSION})"
    assert modules.startswith("modules: ") and "entities " in modules

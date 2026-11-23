"""Module install/upgrade/uninstall through uv in a real org project (slow).

Covers: whole-set resolution failing cleanly (nothing half-installed), the
fresh-process trust/compatibility check with rollback, migrations run on
install, and uninstall dropping projections only.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.tasks.server
from click.testing import CliRunner
from sqlalchemy import create_engine, inspect
from tgzr.orgs.org.cli import main
from tgzr.orgs.org.installer import InstallError, install, uninstall
from tgzr.orgs.org.settings import load_settings

REPO = Path(__file__).resolve().parents[1]
# The folder holding the package checkouts: tgzr.orgs.org, tgzr.orgs.connect and the
# first-party modules are siblings there (D41-D43).
MODULES_DIR = Path(os.environ.get("TGZR_PACKAGES_DIR", REPO.parent))

pytestmark = pytest.mark.slow

BAD_PYPROJECT = """\
[project]
name = "tgzr-futuremod"
version = "1.0.0"
requires-python = ">=3.12"
dependencies = ["tgzr.orgs.org>=0.1"]

[project.entry-points."tgzr.orgs.modules"]
futuremod = "tgzr_futuremod:module"

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"
"""
BAD_MODULE = """\
from tgzr.orgs.org.modules import Module
module = Module("futuremod", "1.0.0", publisher="platform", org_api=">=3,<4")
"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    if not shutil.which("uv"):
        pytest.skip("uv not installed")
    for k in [k for k in __import__("os").environ if k.startswith("TGZR_ORG_")]:
        monkeypatch.delenv(k)
    proj = tmp_path / "acme"
    r = CliRunner().invoke(
        main, ["init", str(proj), "--organization", "Acme", "--editable-packages-dir", str(MODULES_DIR)]
    )
    assert r.exit_code == 0, r.output
    monkeypatch.chdir(proj)
    return proj


def test_install_conflict_incompatible_and_uninstall(project, tmp_path):
    settings = load_settings(project_dir=project)

    # 1. Install a first-party module from a local path.
    report = install(settings, str(MODULES_DIR / "tgzr.orgs.modules.directory"))
    text = "\n".join(report.log)
    assert f"modules ok: directory {tgzr.orgs.modules.directory.__version__}" in text
    assert f"installed directory {tgzr.orgs.modules.directory.__version__}" in text
    assert report.backup is None or report.backup.exists()
    db = create_engine(f"sqlite:///{project / 'data' / 'org.sqlite'}")
    assert "directory_people" in inspect(db).get_table_names()
    lock = (project / "uv.lock").read_text()
    assert 'name = "tgzr-orgs-modules-directory"' in lock  # uv.lock: normalised name

    # 1b. A module building on it, from a local path too (regression:
    # "conflicting URLs for package tgzr.orgs.modules.directory" when paths were not editable).
    report = install(settings, str(MODULES_DIR / "tgzr.orgs.modules.tasks"))
    assert f"installed tasks {tgzr.orgs.modules.tasks.__version__}" in "\n".join(report.log)
    assert "tasks_assignments" in inspect(db).get_table_names()

    # 2. A conflicting requirement fails resolution; nothing changes.
    before = (project / "pyproject.toml").read_text(), (project / "uv.lock").read_text()
    with pytest.raises(InstallError, match="dependency resolution failed"):
        install(settings, "sqlalchemy<2")  # tgzr.orgs.org needs >=2
    assert ((project / "pyproject.toml").read_text(), (project / "uv.lock").read_text()) == before

    # 3. A module for an incompatible org API is refused and rolled back.
    bad = tmp_path / "futuremod"
    (bad / "src" / "tgzr_futuremod").mkdir(parents=True)
    (bad / "pyproject.toml").write_text(BAD_PYPROJECT)
    (bad / "src" / "tgzr_futuremod" / "__init__.py").write_text(BAD_MODULE)
    with pytest.raises(InstallError, match="supports org module API >=3,<4"):
        install(settings, str(bad))
    assert ((project / "pyproject.toml").read_text(), (project / "uv.lock").read_text()) == before
    # The project environment is clean again (checked in a fresh process).
    out = subprocess.run(
        ["uv", "run", "--no-sync", "tgzr.orgs.org", "modules", "check"], cwd=project, capture_output=True, text=True
    )
    assert out.returncode == 0 and "futuremod" not in out.stdout, out.stderr

    # 4. Uninstall drops projections, keeps events, removes the package.
    rep = uninstall(settings, "tasks", "tgzr.orgs.modules.tasks")
    assert "removed tgzr.orgs.modules.tasks" in rep.log
    rep = uninstall(settings, "directory", "tgzr.orgs.modules.directory")
    assert "removed tgzr.orgs.modules.directory" in rep.log
    assert "directory_people" not in inspect(db).get_table_names()
    assert "tgzr.orgs.modules.directory" not in (project / "pyproject.toml").read_text()
    db.dispose()


def test_the_org_installs_the_org_extra():
    """api.md: a module package's base install is its contract; the org installs <name>[org]."""
    from tgzr.orgs.org.installer import with_org_extra

    assert with_org_extra("acme.tickets") == "acme.tickets[org]"
    assert with_org_extra("acme.tickets>=1.2") == "acme.tickets[org]>=1.2"
    assert with_org_extra("acme.tickets[extra]>=1") == "acme.tickets[extra,org]>=1"
    assert with_org_extra("../acme-tickets") == "../acme-tickets"  # a local checkout, unchanged

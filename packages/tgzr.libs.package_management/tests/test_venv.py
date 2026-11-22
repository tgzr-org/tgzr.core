"""Standalone virtual environments with uv (slow: runs uv against local wheels)."""

from __future__ import annotations

import shutil
import sys

import pytest
from pm_wheels import make_wheel
from tgzr.libs.package_management.venv import VenvError, create_venv, pip_install, pip_list, venv_python

pytestmark = pytest.mark.slow


@pytest.fixture
def wheels(tmp_path):
    if not shutil.which("uv"):
        pytest.skip("uv not installed")
    folder = tmp_path / "wheels"
    folder.mkdir()
    make_wheel(folder, "acme-plugin", "1.0.0", ("acme-base>=1",))
    make_wheel(folder, "acme-plugin", "2.0.0", ("acme-base>=1",))
    make_wheel(folder, "acme-base", "1.2.0")
    return folder


def test_create_install_list(tmp_path, wheels):
    env = tmp_path / "env"
    python = create_venv(env, sys.executable)
    assert python == venv_python(env) and python.exists()
    pip_install(python, ["acme-plugin==1.0.0"], find_links=[wheels], no_index=True)
    assert pip_list(python) == {"acme-plugin": "1.0.0", "acme-base": "1.2.0"}
    pip_install(python, ["acme-plugin==2.0.0"], find_links=[wheels], no_index=True)
    assert pip_list(python)["acme-plugin"] == "2.0.0"


def test_errors(tmp_path, wheels):
    env = tmp_path / "env"
    python = create_venv(env, sys.executable)
    with pytest.raises(VenvError, match="already exists"):
        create_venv(env, sys.executable)
    with pytest.raises(VenvError, match="uv pip install failed"):
        pip_install(python, ["acme-plugin==9"], find_links=[wheels], no_index=True)
    assert pip_list(python) == {}


def test_editable(tmp_path):
    if not shutil.which("uv"):
        pytest.skip("uv not installed")
    project = tmp_path / "proj"
    (project / "src" / "acme_local").mkdir(parents=True)
    (project / "src" / "acme_local" / "__init__.py").write_text("")
    (project / "pyproject.toml").write_text(
        '[project]\nname = "acme-local"\nversion = "0.3.0"\n'
        '[build-system]\nrequires = ["hatchling"]\nbuild-backend = "hatchling.build"\n'
    )
    python = create_venv(tmp_path / "env", sys.executable)
    pip_install(python, [], editables=[project])
    assert pip_list(python) == {"acme-local": "0.3.0"}

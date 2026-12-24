"""Real uv builds against PyPI with a tiny package (slow, network)."""

from __future__ import annotations

import hashlib
import subprocess

import pytest
from tgzr.edge.agent import BuildRequest, EnvStore, UvBuilder
from tgzr.libs.package_management.uv import uv_executable

pytestmark = pytest.mark.slow


def _lock(tmp_path, requirement: str, python_version: str) -> tuple[str, str]:
    req = tmp_path / f"req-{hashlib.sha256(requirement.encode()).hexdigest()[:8]}.in"
    req.write_text(requirement + "\n")
    out = subprocess.run(
        [
            uv_executable(),
            "pip",
            "compile",
            str(req),
            "--generate-hashes",
            "--no-header",
            "--python-version",
            python_version,
            "--index",
            "pypi=https://pypi.org/simple",
            "--quiet",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    text = "# index: pypi=https://pypi.org/simple\n" + out
    return hashlib.sha256(text.encode()).hexdigest(), text


def test_a_real_venv_build(tmp_path):
    store = EnvStore(tmp_path / "envs", builder=UvBuilder())
    lock_hash, text = _lock(tmp_path, "iniconfig==2.0.0", "3.12")
    info = store.ensure(BuildRequest(lock_hash, text, interpreter="3.12"))
    assert info.ready and info.python.exists()
    out = subprocess.run(
        [str(info.python), "-c", "import iniconfig, sys; print(sys.version_info[:2])"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert out.strip() == "(3, 12)"

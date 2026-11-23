"""Real uv builds against PyPI with a tiny package (slow, network)."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys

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


def _other_python() -> str | None:
    """An installed interpreter of another minor version than the agent's."""
    mine = f"{sys.version_info.major}.{sys.version_info.minor}"
    for version in ("3.11", "3.13", "3.12", "3.10"):
        if version == mine:
            continue
        r = subprocess.run([uv_executable(), "python", "find", version], capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    return None


def test_a_real_venv_build(tmp_path):
    store = EnvStore(tmp_path / "envs", builder=UvBuilder())
    lock_hash, text = _lock(tmp_path, "iniconfig==2.0.0", "3.12")
    info = store.ensure(BuildRequest(lock_hash, text, interpreter="3.12"))
    assert info.ready and info.python is not None and info.python.exists()
    out = subprocess.run(
        [str(info.python), "-c", "import iniconfig, sys; print(sys.version_info[:2])"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert out.strip() == "(3, 12)"


def test_a_real_target_build_with_another_interpreter(tmp_path):
    other = _other_python()
    if other is None:
        pytest.skip("no interpreter of another version installed (uv python install 3.11)")
    version = subprocess.run(
        [other, "-c", "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}')"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    store = EnvStore(tmp_path / "envs", builder=UvBuilder())
    lock_hash, text = _lock(tmp_path, "iniconfig==2.0.0", version)
    info = store.ensure(BuildRequest(lock_hash, text, kind="target", interpreter=other))
    assert info.ready and (info.env_path / "iniconfig").is_dir()
    code = f"import sys; sys.path.insert(0, {str(info.env_path)!r}); import iniconfig; print(iniconfig.__file__)"
    out = subprocess.run([other, "-c", code], capture_output=True, text=True, check=True).stdout
    assert str(info.env_path) in out


def test_end_to_end_three_shots_two_environments(tmp_path, fake_org):
    """Two shots with different specs give two environments; a third equal to the first reuses its environment."""
    from tgzr.edge.agent import Agent, TokenBroker
    from tgzr.orgs.connect import MemoryTokenStore, Tokens

    store = MemoryTokenStore()
    store.save(fake_org.url, Tokens(access_token="t", expires_at=9e12))
    agent = Agent(tmp_path / "home", broker=TokenBroker(tmp_path / "locks", store=store))
    agent.publisher_policy.approve("https://pypi.org/simple", "pypi")  # an unmanaged home (V3-D26)
    h1, t1 = _lock(tmp_path, "iniconfig==2.0.0", "3.12")
    h2, t2 = _lock(tmp_path, "iniconfig==1.1.1", "3.12")
    fake_org.add_context("SH010", h1, t1)
    fake_org.add_context("SH020", h2, t2)
    fake_org.add_context("SH030", h1, t1)
    seen = {}
    for shot in ("SH010", "SH020", "SH030"):
        out = tmp_path / f"{shot}.json"
        code = f"import iniconfig, json, os; json.dump([os.environ['TGZR_LOCK_HASH'], iniconfig.__file__], open({str(out)!r}, 'w'))"
        record, _ = agent.run(fake_org.url, shot, "python", ["python", "-c", code])
        assert record.popen is not None and record.popen.wait(120) == 0
        seen[shot] = json.loads(out.read_text())
    assert seen["SH010"] == seen["SH030"] and seen["SH010"][0] == h1
    assert seen["SH020"][0] == h2
    assert len(agent.store.all()) == 2

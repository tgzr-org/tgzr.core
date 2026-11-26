"""The environment store: concurrent builds, failures, --target builds, the
publisher policy, index credentials."""

from __future__ import annotations

import json
import threading

import pytest
from agent_fakes import FakeBuilder
from tgzr.edge.agent import (
    AcceptedIndexes,
    BuildFailed,
    BuildRequest,
    EnvStore,
    IndexRef,
    PolicyRefused,
    UvBuilder,
    index_env,
    lock_indexes,
    plain_error,
)

H1 = "a1" + "0" * 62
H2 = "b2" + "0" * 62
LOCK = "# spec_hash: s\n# index: studio=https://pkgs.studio.example/simple\niniconfig==2.0.0 --hash=sha256:00\n"


def test_two_concurrent_ensure_calls_build_once(tmp_path):
    builder = FakeBuilder(delay=0.3)
    store = EnvStore(tmp_path / "envs", builder=builder)
    results, messages = [], []

    def ensure() -> None:
        results.append(store.ensure(BuildRequest(H1, LOCK), messages.append))

    threads = [threading.Thread(target=ensure) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert builder.builds == [H1]
    assert len(results) == 2 and all(r.ready for r in results)
    assert "built by another request" in messages
    folder = tmp_path / "envs" / H1[:2] / H1
    env = json.loads((folder / "env.json").read_text())
    assert env["status"] == "ready" and env["kind"] == "venv" and env["size"] >= 1000
    assert (folder / "lock.txt").read_text() == LOCK
    assert (folder / "build.log").exists()
    assert store.ensure(BuildRequest(H1, LOCK)).ready and builder.builds == [H1]  # reused


def test_a_failed_build_is_a_sentence_and_is_retried(tmp_path):
    builder = FakeBuilder()
    builder.fail = "error: No solution found when resolving dependencies"
    store = EnvStore(tmp_path / "envs", builder=builder)
    with pytest.raises(BuildFailed) as e:
        store.ensure(BuildRequest(H1, LOCK))
    assert str(e.value) == "It does not work with what is already installed."
    info = store.get(H1)
    assert info is not None and info.status == "failed" and not info.ready
    assert info.error == str(e.value)
    assert "fake uv output" in (info.path / "build.log").read_text()
    builder.fail = None
    assert store.ensure(BuildRequest(H1, LOCK)).ready
    assert builder.builds == [H1, H1]


def test_plain_error_mapping():
    assert plain_error("httpx.ConnectError: boom") == "The package source could not be reached: check your connection."
    assert plain_error("Because foo was not found in the package registry") == (
        "It is not available from your organization's sources."
    )
    assert plain_error("weird") == "Something went wrong while building the environment."


def test_target_build_uses_the_given_interpreter(tmp_path):
    """A --target build with an interpreter other than the agent's."""
    calls = []

    def runner(cmd, env, log):
        calls.append(list(cmd))
        return 0

    store = EnvStore(tmp_path / "envs", builder=UvBuilder(uv="uv", runner=runner))
    dcc_python = str(tmp_path / "blender" / "python" / "bin" / "python3.11")
    info = store.ensure(BuildRequest(H1, LOCK, kind="target", interpreter=dcc_python))
    assert info.ready and info.kind == "target" and info.python is None
    assert info.env_path == info.path / "site"
    [cmd] = calls
    assert cmd[:3] == ["uv", "pip", "install"]
    assert cmd[cmd.index("--python") + 1] == dcc_python
    assert cmd[cmd.index("--target") + 1] == str(info.path / "site")
    assert "--no-deps" in cmd and "--require-hashes" in cmd
    assert cmd[cmd.index("--default-index") + 1] == "https://pkgs.studio.example/simple"


def test_venv_build_commands(tmp_path):
    calls = []
    store = EnvStore(tmp_path / "envs", builder=UvBuilder(uv="uv", runner=lambda c, e, log: calls.append(c) or 0))
    store.ensure(BuildRequest(H2, LOCK, interpreter="3.12"))
    assert [c[1:3] for c in calls] == [
        ["python", "install"],
        ["venv", str(tmp_path / "envs" / H2[:2] / H2 / "venv")],
        ["pip", "sync"],
    ]
    assert "--require-hashes" in calls[2]


def test_lock_header_indexes():
    text = (
        "# index: https://pypi.org/simple\n"
        "# indexes: vendorb=https://pkgs.vendorb.example/simple, https://other.example/simple/\n"
        "--extra-index-url https://extra.example/simple\n"
        "--index-url https://pypi.org/simple/\n"
        "foo==1 --hash=sha256:00\n"
    )
    refs = lock_indexes(text)
    assert [r.url for r in refs] == [
        "https://pypi.org/simple",
        "https://pkgs.vendorb.example/simple",
        "https://other.example/simple/",
        "https://extra.example/simple",
    ]
    assert refs[1].name == "vendorb" and refs[1].env_name == "VENDORB"


def test_an_index_refused_by_the_publisher_policy(tmp_path):
    builder = FakeBuilder()
    policy = AcceptedIndexes({"studio": "https://pkgs.studio.example/simple/"}, managing_org="Studio A")
    store = EnvStore(tmp_path / "envs", builder=builder, policy=policy)
    assert store.ensure(BuildRequest(H1, LOCK)).ready  # accepted (trailing slash and case ignored)
    vendor_lock = "# index: vendorb-dev=https://pkgs.vendorb.example/simple\nfoo==1 --hash=sha256:00\n"
    with pytest.raises(PolicyRefused) as e:
        store.ensure(BuildRequest(H2, vendor_lock, org="Vendor B", what="SH010"))
    assert str(e.value) == (
        "SH010 of Vendor B needs packages from publisher vendorb-dev (https://pkgs.vendorb.example/simple), "
        "which Studio A does not accept. Ask your admin."
    )
    assert builder.builds == [H1]  # refused before building
    assert store.get(H2) is None


def test_private_index_credentials_from_the_keyring(tmp_path, memory_keyring):
    memory_keyring.set_password(
        "tgzr.agent.index", "https://pkgs.studio.example/simple", json.dumps({"username": "u", "password": "p"})
    )
    builder = FakeBuilder()
    EnvStore(tmp_path / "envs", builder=builder).ensure(BuildRequest(H1, LOCK))
    assert builder.envs == [{"UV_INDEX_STUDIO_USERNAME": "u", "UV_INDEX_STUDIO_PASSWORD": "p"}]
    assert index_env([IndexRef("pypi", "https://pypi.org/simple")]) == {}


def test_pins_and_bad_hashes(tmp_path):
    store = EnvStore(tmp_path / "envs", builder=FakeBuilder())
    store.pin(H1)
    store.pin(H2)
    store.pin(H2, False)
    assert store.pins() == {H1}
    with pytest.raises(ValueError):
        store.folder("../../etc")


def test_builds_pass_the_indexes_as_the_lock_was_resolved(tmp_path):
    """The org resolves with the first index as uv's default (searched last) and the others
    before it: an install with another order looked for a pinned version on an index that
    lacked it (andarta: a package of the org's own index also on tgzr/beta, older)."""
    calls = []
    store = EnvStore(tmp_path / "envs", builder=UvBuilder(uv="uv", runner=lambda c, e, log: calls.append(c) or 0))
    lock = (
        "# indexes: tgzr=https://pi.example/tgzr/beta, own=https://pi.example/own/beta\n"
        "iniconfig==2.0.0 --hash=sha256:00\n"
    )
    store.ensure(BuildRequest(H2, lock, interpreter="3.12"))
    sync = calls[-1]
    assert sync[sync.index("--default-index") + 1] == "https://pi.example/tgzr/beta"
    assert sync[sync.index("--index") + 1] == "https://pi.example/own/beta"
    assert sync.count("--index") == 1

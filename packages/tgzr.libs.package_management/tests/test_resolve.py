"""Targets, merging declarations, and resolving with uv for another platform."""

from __future__ import annotations

import shutil

import pytest
from packaging.requirements import Requirement
from pm_wheels import make_wheel
from tgzr.libs.package_management.resolve import (
    Declared,
    ResolutionError,
    Target,
    TargetError,
    index_args,
    merge,
    resolve,
)

LINUX = Target("3.12", "x86_64-unknown-linux-gnu")
WINDOWS = Target("3.12", "x86_64-pc-windows-msvc")
MAC = Target("3.13.1", "aarch64-apple-darwin")


def test_target_validation():
    for bad in [
        ("3", "x86_64-unknown-linux-gnu"),
        ("2.7", "x86_64-unknown-linux-gnu"),
        ("3.12", "linux"),
        ("3.12", "x86_64-unknown-plan9"),
        ("3.12", "mips-unknown-linux-gnu"),
        ("3.12", "X86_64-pc-windows-msvc"),
    ]:
        with pytest.raises(TargetError):
            Target(*bad)


def test_marker_environment():
    env = WINDOWS.marker_environment()
    assert (env["sys_platform"], env["platform_system"], env["os_name"], env["platform_machine"]) == (
        "win32",
        "Windows",
        "nt",
        "AMD64",
    )
    env = MAC.marker_environment()
    assert (env["sys_platform"], env["platform_machine"], env["python_version"], env["python_full_version"]) == (
        "darwin",
        "arm64",
        "3.13",
        "3.13.1",
    )
    assert LINUX.marker_environment()["python_full_version"] == "3.12.0"


def _d(source: str, req: str) -> Declared:
    return Declared(source, Requirement(req))


def test_merge_intersects_and_skips_other_platforms():
    merged = merge(
        [
            _d("notes", "Acme.Plugin>=1.0"),
            _d("tasks", "acme-plugin[ui]<2"),
            _d("tasks", "acme.plugin>=1.0"),
            _d("win", "win-only; sys_platform == 'win32'"),
            _d("old", "old-py; python_version < '3.10'"),
        ],
        LINUX,
    )
    assert [m.name for m in merged] == ["acme-plugin"]
    m = merged[0]
    assert m.sources == ["notes", "tasks"]
    assert str(m.requirement) == "acme-plugin[ui]<2,>=1.0"
    assert [m.name for m in merge([_d("win", "win-only; sys_platform == 'win32'")], WINDOWS)] == ["win-only"]


def test_merge_refuses_urls():
    with pytest.raises(ValueError, match="URL requirement"):
        merge([_d("x", "foo @ https://example.com/foo.whl")], LINUX)


def test_resolve_needs_an_index():
    assert resolve([], LINUX) == {}
    with pytest.raises(ResolutionError, match="no package index"):
        resolve([Requirement("foo")], LINUX)


@pytest.fixture
def wheels(tmp_path):
    if not shutil.which("uv"):
        pytest.skip("uv not installed")
    make_wheel(tmp_path, "acme-plugin", "1.0.0", ("acme-base>=1",))
    make_wheel(tmp_path, "acme-plugin", "1.5.0", ("acme-base>=1", "acme-win>=1; sys_platform == 'win32'"))
    make_wheel(tmp_path, "acme-plugin", "2.0.0", ("acme-base>=2",))
    make_wheel(tmp_path, "acme-base", "1.2.0")
    make_wheel(tmp_path, "acme-base", "2.0.0")
    make_wheel(tmp_path, "acme-win", "1.0.0")
    return str(tmp_path)


@pytest.mark.slow
def test_resolve_for_platform(wheels):
    reqs = [Requirement("acme-plugin<2")]
    assert resolve(reqs, LINUX, find_links=[wheels]) == {"acme-plugin": "1.5.0", "acme-base": "2.0.0"}
    assert resolve(reqs, WINDOWS, find_links=[wheels]) == {
        "acme-plugin": "1.5.0",
        "acme-base": "2.0.0",
        "acme-win": "1.0.0",
    }


@pytest.mark.slow
def test_resolve_conflict(wheels):
    with pytest.raises(ResolutionError, match="acme-plugin"):
        resolve([Requirement("acme-plugin>=2"), Requirement("acme-plugin<2")], LINUX, find_links=[wheels])


def test_target_current():
    assert Target.current(machine="AMD64", sys_platform="win32", python_version="3.12") == WINDOWS
    assert Target.current(machine="ARM64", sys_platform="win32", python_version="3.12").python_platform == (
        "aarch64-pc-windows-msvc"
    )
    assert Target.current(machine="arm64", sys_platform="darwin", python_version="3.13").python_platform == (
        "aarch64-apple-darwin"
    )
    assert Target.current(machine="x86_64", sys_platform="darwin", python_version="3.13").python_platform == (
        "x86_64-apple-darwin"
    )
    assert Target.current(machine="x86_64", sys_platform="linux", python_version="3.12", libc="gnu") == LINUX
    assert Target.current(
        machine="aarch64", sys_platform="linux", python_version="3.12", libc="musl"
    ).python_platform == ("aarch64-unknown-linux-musl")
    here = Target.current()  # this machine: must be a valid target
    assert here.python_version.count(".") == 1
    for machine, plat in [("sparc", "linux"), ("x86_64", "freebsd14"), ("mips", "darwin")]:
        with pytest.raises(TargetError):
            Target.current(machine=machine, sys_platform=plat)


def test_index_args_the_first_is_the_default_searched_last():
    assert index_args([]) == ["--no-index"]  # never PyPI
    assert index_args(["https://a/simple"]) == ["--default-index", "https://a/simple"]
    assert index_args(["https://a/simple", "https://b/simple", "https://c/simple"]) == [
        "--default-index",
        "https://a/simple",
        "--index",
        "https://b/simple",
        "--index",
        "https://c/simple",
    ]

"""tools/release.py: workspace checks, sibling pinning and wheel verification."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _release():
    spec = importlib.util.spec_from_file_location("release", ROOT / "tools" / "release.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["release"] = module
    spec.loader.exec_module(module)
    return module


release = _release()

MEMBER = """\
[project]
name = "{name}"
dynamic = ["version"]
requires-python = ">=3.12"
dependencies = {deps}

[project.optional-dependencies]
org = {extra}

[tool.uv]
cache-keys = [{{ file = "pyproject.toml" }}]

[tool.hatch.version]
source = "vcs"
raw-options = {{ root = "../.." }}

[tool.hatch.build.hooks.vcs]
version-file = "src/x/_version.py"
"""


def make_repo(tmp_path: Path, a_deps: str = '["httpx>=0.27"]', b_deps: str = '["tgzr.a"]', b_extra: str = "[]"):
    (tmp_path / "pyproject.toml").write_text('[tool.uv.sources]\n"tgzr.a" = { workspace = true }\n')
    for name, deps, extra in (("tgzr.a", a_deps, "[]"), ("tgzr.b", b_deps, b_extra)):
        (tmp_path / "packages" / name).mkdir(parents=True)
        (tmp_path / "packages" / name / "pyproject.toml").write_text(MEMBER.format(name=name, deps=deps, extra=extra))
    return tmp_path


def test_check_reports_missing_sources_and_versioned_siblings(tmp_path):
    root = make_repo(tmp_path, b_deps='["tgzr.a>=0.2"]', b_extra="[\"tgzr.a[x]>=1; python_version>='3.12'\"]")
    problems = release.check(root)
    assert any("lacks 'tgzr.b'" in p for p in problems)
    assert sum("must be named without a version" in p for p in problems) == 2


def test_fix_rewrites_sources_and_strips_versions_keeping_extras_and_markers(tmp_path):
    root = make_repo(
        tmp_path, b_deps='["tgzr.a>=0.2", "httpx>=0.27"]', b_extra="[\"tgzr.a[x]>=1; python_version >= '3.12'\"]"
    )
    assert release.check(root, fix=True) == []
    assert release.check(root) == []
    project = tomllib.loads((root / "packages" / "tgzr.b" / "pyproject.toml").read_text())["project"]
    assert project["dependencies"] == ["tgzr.a", "httpx>=0.27"]  # third-party ranges are kept
    assert project["optional-dependencies"]["org"] == ['tgzr.a[x]; python_version >= "3.12"']
    assert '"tgzr.b" = {workspace = true}' in (root / "pyproject.toml").read_text()


def test_check_requires_the_repository_tag_as_version_source(tmp_path):
    root = make_repo(tmp_path)
    release.check(root, fix=True)
    py = root / "packages" / "tgzr.a" / "pyproject.toml"
    py.write_text(py.read_text().replace('raw-options = { root = "../.." }\n', ""))
    assert any("root = '../..'" in p for p in release.check(root))


def test_pin_siblings(tmp_path):
    root = make_repo(tmp_path, b_extra="[\"tgzr.a[x]; sys_platform == 'linux'\"]")
    release.pin_siblings(root, "3.1.0")
    project = tomllib.loads((root / "packages" / "tgzr.b" / "pyproject.toml").read_text())["project"]
    assert project["dependencies"] == ["tgzr.a==3.1.0"]
    assert project["optional-dependencies"]["org"] == ['tgzr.a[x]==3.1.0; sys_platform == "linux"']


def _wheel(dist: Path, name: str, version: str, requires: list[str]) -> None:
    dist.mkdir(exist_ok=True)
    norm = name.replace(".", "_")
    meta = f"Metadata-Version: 2.4\nName: {name}\nVersion: {version}\n" + "".join(
        f"Requires-Dist: {r}\n" for r in requires
    )
    with zipfile.ZipFile(dist / f"{norm}-{version}-py3-none-any.whl", "w") as zf:
        zf.writestr(f"{norm}-{version}.dist-info/METADATA", meta)


def test_verify_wheels(tmp_path):
    dist = tmp_path / "dist"
    names = {"tgzr-a", "tgzr-b", "tgzr-c"}
    _wheel(dist, "tgzr.a", "3.0.0", ["httpx>=0.27"])
    _wheel(dist, "tgzr.b", "3.0.0", ["tgzr.a>=3.0.0"])
    _wheel(dist, "tgzr.c", "3.0.1", ["tgzr.a @ file:///src/tgzr.a"])
    problems = release.verify_wheels(dist, "3.0.0", names)
    assert any("tgzr_b" in p and "not pinned" in p for p in problems)
    assert any("tgzr_c" in p and "version '3.0.1'" in p for p in problems)
    assert any("tgzr_c" in p and "path or workspace reference" in p for p in problems)
    assert release.verify_wheels(dist, "3.0.0", names | {"tgzr-d"})[-1] == "no wheel was built for tgzr-d"


def test_both_window_programs_are_needed(tmp_path, capsys):
    (tmp_path / "tgzr-desktop-window").write_bytes(b"")
    with pytest.raises(FileNotFoundError, match="tgzr-desktop-window.exe"):
        release.window_programs(tmp_path)
    with pytest.raises(SystemExit):  # said, never forgotten
        release.main(["build", "--version", "3.0.0"])
    assert "--window-programs" in capsys.readouterr().err


@pytest.mark.slow
def test_dry_run_release_builds_every_wheel_without_touching_the_checkout(tmp_path):
    # What a release could change in the checkout: the members' pyproject files and the root's.
    # (Comparing the whole `git status` fails whenever someone edits other files meanwhile.)
    def pyprojects() -> dict[str, bytes]:
        files = [ROOT / "pyproject.toml", *sorted(ROOT.glob("packages/*/pyproject.toml"))]
        return {str(f): f.read_bytes() for f in files}

    before = pyprojects()
    out = tmp_path / "dist"
    programs = tmp_path / "programs"
    for name in release.WINDOW_PROGRAMS.values():
        (programs / name).mkdir(parents=True)  # as `gh run download` leaves them: a folder each
        (programs / name / name).write_bytes(b"a program")
    command = [sys.executable, str(ROOT / "tools" / "release.py"), "build", "--version", "3.0.0.dev0"]
    proc = subprocess.run(
        [*command, "--window-programs", str(programs), "--out", str(out)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "nothing uploaded" in proc.stdout
    wheels = list(out.glob("*.whl"))
    assert len(wheels) == len(release.members(ROOT)) + 1  # the Rust window: one per system
    window = {w.name.split("-", 2)[2]: w for w in wheels if w.name.startswith("tgzr_edge_desktop_rust-")}
    assert set(window) == {"py3-none-win_amd64.whl", "py3-none-manylinux_2_35_x86_64.whl"}
    for wheel in window.values():
        with zipfile.ZipFile(wheel) as zf:
            [program] = [i for i in zf.infolist() if "/bin/" in i.filename]
            assert program.filename.endswith(".exe") == ("win_amd64" in wheel.name)
            assert program.external_attr >> 16 & 0o111  # it can be run
    assert pyprojects() == before

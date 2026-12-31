"""Lockstep release of every platform package in tgzr.core (V3-D3).

Commands (run from the repository root with ``uv run python tools/release.py``):

``check``
    The workspace is consistent: the root ``[tool.uv.sources]`` has one
    ``{ workspace = true }`` line per member, members name their ``tgzr.*``
    siblings without a version, and every member takes its version from the
    repository's git tag (hatch-vcs with ``root = "../.."``).

``fix``
    Rewrites what ``check`` refuses and can be fixed mechanically: the root
    sources and version specifiers on siblings.

``build --version X.Y.Z --window-programs FOLDER [--publish] [--in-place]``
    Pins every sibling to ``==X.Y.Z``, builds every wheel and sdist with
    ``uv build --all-packages`` and checks each wheel's ``METADATA``. By default
    the pinning happens in a temporary copy of the repository, so the working
    tree is never changed; CI passes ``--in-place`` because its checkout is
    thrown away. Nothing is uploaded unless ``--publish`` is given.

    ``FOLDER`` holds the Rust window's two programs, built and tested by
    ``.github/workflows/desktop-window.yml`` (``gh run download <run> --dir FOLDER``):
    tgzr.edge.desktop_rust gets one wheel per system, each with its program.
    ``--no-window-programs`` instead makes a trial build: its Rust window does not open.

Releases are made by hand (the WORKLOG's "Releases", in tgzr.pm.claude): build, upload the wheels, then push the
tag ``v<version>``; a GitHub release on that tag builds the tgzr executables.
"""

from __future__ import annotations

import argparse
import email.message
import email.parser
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Set
from dataclasses import dataclass
from pathlib import Path

import tomlkit
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INDEX = "https://pi.public.tgzr.net/tgzr/beta"
SIBLING_PREFIX = "tgzr."
WINDOW_PACKAGE = "tgzr.edge.desktop_rust"
# Its program per wheel platform. Linux: built on Ubuntu 22.04 (glibc 2.35).
WINDOW_PROGRAMS = {"win_amd64": "tgzr-desktop-window.exe", "manylinux_2_35_x86_64": "tgzr-desktop-window"}


@dataclass(frozen=True)
class Member:
    name: str
    path: Path

    @property
    def pyproject(self) -> Path:
        return self.path / "pyproject.toml"


def members(root: Path = ROOT) -> list[Member]:
    """Every workspace member: one folder per distribution under ``packages/``."""
    found = []
    for pyproject in sorted((root / "packages").glob("*/pyproject.toml")):
        data = tomlkit.parse(pyproject.read_text(encoding="utf-8"))
        name = str(data["project"]["name"])
        found.append(Member(name=name, path=pyproject.parent))
    return found


def _is_sibling(req: Requirement, names: Set[str]) -> bool:
    return canonicalize_name(req.name) in names


def _requirement_lists(doc: tomlkit.TOMLDocument):
    """Yield (label, array) for every list of requirements in a pyproject."""
    project = doc.get("project", {})
    if "dependencies" in project:
        yield "dependencies", project["dependencies"]
    for extra, reqs in project.get("optional-dependencies", {}).items():
        yield f"optional-dependencies.{extra}", reqs
    for group, reqs in doc.get("dependency-groups", {}).items():
        yield f"dependency-groups.{group}", reqs


def _strip_specifier(req: Requirement) -> str:
    text = req.name
    if req.extras:
        text += "[" + ",".join(sorted(req.extras)) + "]"
    if req.marker:
        text += f"; {req.marker}"
    return text


def _pin(req: Requirement, version: str) -> str:
    text = req.name
    if req.extras:
        text += "[" + ",".join(sorted(req.extras)) + "]"
    text += f"=={version}"
    if req.marker:
        text += f"; {req.marker}"
    return text


# ---------------------------------------------------------------------------
# check / fix
# ---------------------------------------------------------------------------


def check(root: Path = ROOT, fix: bool = False) -> list[str]:
    """Return the problems found (after fixing what can be fixed, if asked)."""
    problems: list[str] = []
    mems = members(root)
    names = {canonicalize_name(m.name) for m in mems}

    # Root sources: exactly one workspace line per member.
    root_py = root / "pyproject.toml"
    root_doc = tomlkit.parse(root_py.read_text(encoding="utf-8"))
    sources = root_doc.setdefault("tool", {}).setdefault("uv", {}).setdefault("sources", tomlkit.table())
    expected = {m.name for m in mems}
    current = set(sources.keys())
    wrong = {n for n in current & expected if dict(sources[n]) != {"workspace": True}}
    if expected != current or wrong:
        if fix:
            for key in list(sources.keys()):
                del sources[key]
            for name in sorted(expected):
                line = tomlkit.inline_table()
                line["workspace"] = True
                sources[name] = line
            root_py.write_text(tomlkit.dumps(root_doc), encoding="utf-8")
        else:
            for n in sorted(expected - current):
                problems.append(f"pyproject.toml: [tool.uv.sources] lacks {n!r} (run tools/release.py fix)")
            for n in sorted(current - expected):
                problems.append(f"pyproject.toml: [tool.uv.sources] names {n!r}, which is not a member")
            for n in sorted(wrong):
                problems.append(f"pyproject.toml: [tool.uv.sources] {n!r} must be {{ workspace = true }}")

    for m in mems:
        rel = m.pyproject.relative_to(root).as_posix()
        doc = tomlkit.parse(m.pyproject.read_text(encoding="utf-8"))
        changed = False
        for label, reqs in _requirement_lists(doc):
            for i, raw in enumerate(list(reqs)):
                try:
                    req = Requirement(str(raw))
                except Exception as exc:  # noqa: BLE001 - report every bad line
                    problems.append(f"{rel}: {label}: cannot parse {raw!r}: {exc}")
                    continue
                if not _is_sibling(req, names):
                    continue
                if req.specifier or req.url:
                    if fix:
                        reqs[i] = _strip_specifier(req)
                        changed = True
                    else:
                        problems.append(
                            f"{rel}: {label}: sibling {req.name!r} must be named without a version "
                            f"(found {str(raw)!r}); releases pin it (run tools/release.py fix)"
                        )
        if changed:
            m.pyproject.write_text(tomlkit.dumps(doc), encoding="utf-8")

        hatch = doc.get("tool", {}).get("hatch", {})
        version_cfg = hatch.get("version", {})
        if version_cfg.get("source") != "vcs":
            problems.append(f"{rel}: [tool.hatch.version] source must be 'vcs'")
        if dict(version_cfg.get("raw-options", {})).get("root") != "../..":
            problems.append(f"{rel}: [tool.hatch.version] raw-options must set root = '../..'")
        vfile = hatch.get("build", {}).get("hooks", {}).get("vcs", {}).get("version-file")
        if not vfile:
            problems.append(f"{rel}: [tool.hatch.build.hooks.vcs] version-file is missing")
        cache_keys = doc.get("tool", {}).get("uv", {}).get("cache-keys")
        if not cache_keys:
            problems.append(f"{rel}: [tool.uv] cache-keys is missing (handoff 09b)")
        if "requires-python" not in doc.get("project", {}):
            problems.append(f"{rel}: [project] requires-python is missing")
    return problems


# ---------------------------------------------------------------------------
# build
# ---------------------------------------------------------------------------


def pin_siblings(root: Path, version: str) -> None:
    """Rewrite every sibling requirement of every member to ``==version``."""
    mems = members(root)
    names = {canonicalize_name(m.name) for m in mems}
    for m in mems:
        doc = tomlkit.parse(m.pyproject.read_text(encoding="utf-8"))
        for _label, reqs in _requirement_lists(doc):
            for i, raw in enumerate(list(reqs)):
                req = Requirement(str(raw))
                if _is_sibling(req, names):
                    reqs[i] = _pin(req, version)
        m.pyproject.write_text(tomlkit.dumps(doc), encoding="utf-8")


def _copy_repo(dest: Path) -> None:
    """Copy what a build needs: the root files and every member, without caches."""
    ignore = shutil.ignore_patterns(
        ".venv",
        "__pycache__",
        "*.pyc",
        ".pytest_cache",
        ".ruff_cache",
        "dist",
        "build",
        "target",
        "_version.py",
        ".nicegui",
    )
    for item in ("pyproject.toml", "README.md", "LICENSE", ".python-version"):
        if (ROOT / item).exists():
            shutil.copy2(ROOT / item, dest / item)
    shutil.copytree(ROOT / "packages", dest / "packages", ignore=ignore)


def wheel_metadata(wheel: Path) -> email.message.Message:
    with zipfile.ZipFile(wheel) as zf:
        meta_name = next(n for n in zf.namelist() if n.endswith(".dist-info/METADATA"))
        return email.parser.Parser().parsestr(zf.read(meta_name).decode("utf-8"))


def verify_wheels(dist: Path, version: str, expected_names: Set[str]) -> list[str]:
    """Check every wheel: version, exact sibling pins, no path references."""
    problems: list[str] = []
    seen: set[str] = set()
    path_like = re.compile(r"@\s*(file:|\.{0,2}/|[A-Za-z]:\\)")
    for wheel in sorted(dist.glob("*.whl")):
        meta = wheel_metadata(wheel)
        name = canonicalize_name(meta["Name"])
        seen.add(name)
        if meta["Version"] != version:
            problems.append(f"{wheel.name}: version {meta['Version']!r}, expected {version!r}")
        for raw in meta.get_all("Requires-Dist") or []:
            if path_like.search(raw) or "workspace" in raw:
                problems.append(f"{wheel.name}: path or workspace reference in Requires-Dist {raw!r}")
                continue
            req = Requirement(raw)
            if canonicalize_name(req.name) in expected_names:
                specs = list(req.specifier)
                if len(specs) != 1 or specs[0].operator != "==" or specs[0].version != version:
                    problems.append(f"{wheel.name}: sibling {raw!r} is not pinned =={version}")
    for missing in sorted(expected_names - seen):
        problems.append(f"no wheel was built for {missing}")
    return problems


def window_programs(folder: Path) -> dict[str, Path]:
    """The program for each wheel platform, anywhere in ``folder``; raises when one is missing."""
    found = {}
    for platform, name in WINDOW_PROGRAMS.items():
        files = sorted(p for p in folder.rglob(name) if p.is_file())
        if len(files) != 1:
            raise FileNotFoundError(f"{folder} must hold one {name} (found {len(files)})")
        found[platform] = files[0]
    return found


def build_window_wheels(work: Path, out: Path, programs: dict[str, Path], env: dict[str, str]) -> None:
    """Replace the window package's wheel without a program by one wheel per system."""
    for wheel in out.glob(f"{WINDOW_PACKAGE.replace('.', '_')}-*.whl"):
        wheel.unlink()
    with tempfile.TemporaryDirectory(prefix="tgzr-window-") as folder:
        for platform, program in programs.items():
            copy = Path(shutil.copy2(program, folder))
            copy.chmod(0o755)  # GitHub's artifacts lose it
            more = {"TGZR_WINDOW_PROGRAM": str(copy), "TGZR_WINDOW_PLATFORM": platform}
            cmd = ["uv", "build", "--package", WINDOW_PACKAGE, "--wheel", "--out-dir", str(out), "--no-sources"]
            print("+", " ".join(cmd), f"({platform})")
            subprocess.run(cmd, cwd=work, env={**env, **more}, check=True)


def build(version: str, out: Path, publish: bool, in_place: bool, index: str, programs_dir: Path | None) -> int:
    try:
        Version(version)
    except InvalidVersion:
        print(f"error: {version!r} is not a PEP 440 version", file=sys.stderr)
        return 2
    try:
        programs = window_programs(programs_dir) if programs_dir is not None else {}
    except FileNotFoundError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if publish and not programs:
        print("error: --publish needs --window-programs", file=sys.stderr)
        return 2
    problems = check(ROOT)
    if problems:
        print("error: the workspace is not consistent; fix these first:", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 1

    expected = {canonicalize_name(m.name) for m in members(ROOT)}
    tmp: tempfile.TemporaryDirectory[str] | None = None
    if in_place:
        work = ROOT
    else:
        tmp = tempfile.TemporaryDirectory(prefix="tgzr-release-")
        work = Path(tmp.name)
        _copy_repo(work)
    try:
        pin_siblings(work, version)
        out = out.resolve()
        if out.exists():
            shutil.rmtree(out)
        env = dict(os.environ, SETUPTOOLS_SCM_PRETEND_VERSION=version)
        cmd = ["uv", "build", "--all-packages", "--out-dir", str(out), "--no-sources"]
        print("+", " ".join(cmd), f"(in {work})")
        subprocess.run(cmd, cwd=work, env=env, check=True)
        if programs:
            build_window_wheels(work, out, programs, env)
        problems = verify_wheels(out, version, expected)
        if problems:
            print("error: the built wheels are wrong:", file=sys.stderr)
            for p in problems:
                print(f"  - {p}", file=sys.stderr)
            return 1
        wheels = sorted(out.glob("*.whl"))
        print(f"ok: {len(wheels)} wheels at {version}, siblings pinned =={version}, no path references")
        if not programs:
            print(f"trial build: {WINDOW_PACKAGE} has no program, its window does not open")
        if publish:
            cmd = ["uv", "publish", "--publish-url", index, *map(str, sorted(out.iterdir()))]
            print("+", " ".join(cmd[:4]), "...")
            subprocess.run(cmd, check=True)
        else:
            print("dry run: nothing uploaded (pass --publish to upload)")
        return 0
    finally:
        if tmp is not None:
            tmp.cleanup()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tools/release.py", description=(__doc__ or "").splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="check the workspace is consistent")
    sub.add_parser("fix", help="fix the root sources and sibling specifiers")
    b = sub.add_parser("build", help="pin siblings, build and verify every wheel")
    b.add_argument("--version", required=True, help="the release version, X.Y.Z (the tag without 'v')")
    b.add_argument("--out", type=Path, default=ROOT / "dist")
    b.add_argument("--publish", action="store_true", help="upload with uv publish after the checks")
    b.add_argument("--in-place", action="store_true", help="pin in this checkout (CI only)")
    b.add_argument("--index", default=DEFAULT_INDEX)
    w = b.add_mutually_exclusive_group(required=True)
    w.add_argument("--window-programs", type=Path, metavar="FOLDER", help="the Rust window's programs (GitHub's)")
    w.add_argument("--no-window-programs", action="store_true", help="a trial build without them")
    args = parser.parse_args(argv)

    if args.cmd in ("check", "fix"):
        problems = check(ROOT, fix=args.cmd == "fix")
        for p in problems:
            print(p)
        if problems:
            return 1
        print(f"ok: {len(members(ROOT))} members consistent")
        return 0
    return build(args.version, args.out, args.publish, args.in_place, args.index, args.window_programs)


if __name__ == "__main__":
    sys.exit(main())

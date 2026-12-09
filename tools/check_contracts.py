"""Check that every module contract imports without the org server (``tgzr.tools.devops ci contracts``, V3-D10).

For each package under ``packages/`` whose distribution is ``tgzr.orgs.contract``
or ``tgzr.orgs.modules.*``, this creates a clean temporary venv, installs
``pydantic`` (with its dependencies), then the package,
``packages/tgzr.orgs.contract`` and the other modules its base install needs (their contract
only: a storage type's contract builds on ``tgzr.orgs.modules.storage``'s) **without
dependencies** (so never ``tgzr.orgs.org``), and imports its contract module:

- ``<import package>.contract`` when ``contract.py`` (or a ``contract/`` package) exists;
- the package itself for ``tgzr.orgs.contract``.

A module without a ``contract.py`` yet is reported as "no contract.py yet (M2)"
and is not a failure, unless ``--strict``. Exit code 1 on any failure.

Usage: ``uv run python tools/check_contracts.py [--strict] [--python X.Y] [distribution...]``
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONTRACT_DIST = "tgzr.orgs.contract"
MODULE_PREFIX = "tgzr.orgs.modules."
SERVER_MODULES = ("tgzr.orgs.org", "sqlalchemy", "fastapi")


@dataclass(frozen=True)
class Target:
    """One package to check."""

    distribution: str
    path: Path
    import_package: str
    contract_module: str | None  # None: no contract.py yet


def _distribution(pyproject: Path) -> str | None:
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return None
    name = data.get("project", {}).get("name")
    return name if isinstance(name, str) else None


def is_contract_distribution(name: str) -> bool:
    return name == CONTRACT_DIST or name.startswith(MODULE_PREFIX)


def discover(root: Path = ROOT) -> list[Target]:
    """The packages to check, sorted by distribution name.

    The import package is the distribution name (src layout:
    ``src/tgzr/orgs/modules/tasks`` for ``tgzr.orgs.modules.tasks``).
    """
    targets: list[Target] = []
    for pyproject in sorted(root.glob("packages/*/pyproject.toml")):
        name = _distribution(pyproject)
        if name is None or not is_contract_distribution(name):
            continue
        pkg_dir = pyproject.parent / "src" / Path(*name.split("."))
        if name == CONTRACT_DIST:
            module: str | None = name
        elif (pkg_dir / "contract.py").is_file() or (pkg_dir / "contract" / "__init__.py").is_file():
            module = f"{name}.contract"
        else:
            module = None
        targets.append(Target(name, pyproject.parent, name, module))
    return sorted(targets, key=lambda t: t.distribution)


def _base_modules(path: Path, root: Path) -> list[Path]:
    """The workspace modules a package's base install needs, and theirs (never an extra)."""
    found: dict[str, Path] = {}
    todo = [path]
    while todo:
        data = tomllib.loads((todo.pop() / "pyproject.toml").read_text(encoding="utf-8"))
        for dep in data.get("project", {}).get("dependencies", []):
            name = dep.split(";")[0].split("[")[0].strip()
            for op in "<>=!~ ":
                name = name.split(op)[0]
            member = root / "packages" / name
            if name.startswith(MODULE_PREFIX) and name not in found and member.is_dir():
                found[name] = member
                todo.append(member)
    return [found[n] for n in sorted(found)]


def _venv_python(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _run(cmd: list[str | os.PathLike[str]], cwd: Path) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", "PYTHONPATH", "UV_PROJECT_ENVIRONMENT")}
    return subprocess.run([str(c) for c in cmd], cwd=cwd, env=env, capture_output=True, text=True)


def _last_lines(text: str, n: int = 6) -> str:
    return "\n".join("      " + line for line in text.strip().splitlines()[-n:])


IMPORT_CHECK = """\
import importlib, sys
importlib.import_module(sys.argv[1])
server = [m for m in {server!r} if m in sys.modules]
if server:
    sys.exit("the contract imported server modules: " + ", ".join(server))
"""


def check_target(target: Target, root: Path = ROOT, python: str | None = None) -> str | None:
    """Install ``target`` in a clean venv and import its contract. ``None`` on success, else the error."""
    assert target.contract_module is not None
    uv = shutil.which("uv")
    if uv is None:
        return "uv is not on PATH: install uv (https://docs.astral.sh/uv/) to run this check"
    with tempfile.TemporaryDirectory(prefix="tgzr-contract-") as tmp:
        work = Path(tmp)
        venv = work / "venv"
        steps: list[tuple[str, list[str | os.PathLike[str]]]] = [
            ("uv venv", [uv, "venv", "--quiet", *(["--python", python] if python else []), venv]),
            ("install pydantic", [uv, "pip", "install", "--quiet", "--python", _venv_python(venv), "pydantic"]),
        ]
        packages = (
            [target.path]
            if target.distribution == CONTRACT_DIST
            else [target.path, root / "packages" / CONTRACT_DIST, *_base_modules(target.path, root)]
        )
        steps.append(
            (
                "install the package without dependencies",
                [uv, "pip", "install", "--quiet", "--no-deps", "--python", _venv_python(venv), *packages],
            )
        )
        code = IMPORT_CHECK.format(server=SERVER_MODULES)
        steps.append(
            (f"import {target.contract_module}", [_venv_python(venv), "-I", "-c", code, target.contract_module])
        )
        for label, cmd in steps:
            result = _run(cmd, cwd=work)
            if result.returncode != 0:
                return f"{label} failed:\n{_last_lines(result.stderr or result.stdout)}"
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("distributions", nargs="*", help="only check these distributions")
    parser.add_argument("--strict", action="store_true", help="a module without contract.py is a failure")
    parser.add_argument("--python", help="the Python version for the venvs (default: uv's choice)")
    args = parser.parse_args(argv)

    targets = discover(ROOT)
    if args.distributions:
        unknown = set(args.distributions) - {t.distribution for t in targets}
        if unknown:
            print(f"not a contract package under packages/: {', '.join(sorted(unknown))}", file=sys.stderr)
            return 2
        targets = [t for t in targets if t.distribution in args.distributions]

    failures = 0
    for target in targets:
        if target.contract_module is None:
            print(f"skip {target.distribution}: no contract.py yet (M2)")
            failures += int(args.strict)
            continue
        error = check_target(target, ROOT, args.python)
        if error is None:
            print(f"ok   {target.distribution}: {target.contract_module} imports without tgzr.orgs.org")
        else:
            print(f"FAIL {target.distribution}: {error}")
            failures += 1
    print(f"{len(targets)} package(s) checked, {failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

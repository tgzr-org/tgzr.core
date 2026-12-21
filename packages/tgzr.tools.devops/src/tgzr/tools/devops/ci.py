"""The repository checks of tgzr.core, run on a developer's machine (V3-D46).

GitHub Actions only builds the release artifacts (the executables, the org image); every
other check is a step here, run from a tgzr.core checkout::

    tgzr.tools.devops ci all                 # workspace, lint, types, skills, schemas, contracts, docs, py310, test
    tgzr.tools.devops ci all --slow --blender --audit
    tgzr.tools.devops ci test --slow         # one check

A check is a list of commands; :func:`run_checks` runs the checks in order, says which
failed, and returns their names. Nothing here is specific to a CI service.
"""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

__all__ = [
    "BLENDER_PACKAGES",
    "BLENDER_TEST_PACKAGES",
    "BLENDER_VERSION",
    "CHECKS",
    "DEFAULT_CHECKS",
    "PY310_PACKAGES",
    "Check",
    "CiError",
    "Runner",
    "blender_archive",
    "blender_check",
    "build_checks",
    "find_repo",
    "install_blender",
    "run_checks",
]

BLENDER_VERSION = "5.3.0"  # dcc.md "Tests", V3-D34
# The packages imported inside Blender: they must install with Blender's own interpreter.
BLENDER_PACKAGES = (
    "tgzr.orgs.contract",
    "tgzr.orgs.connect",
    "tgzr.dcc.core",
    "tgzr.dcc.blender",
    "tgzr.libs.plugins",
    "tgzr.libs.services",
    "tgzr.orgs.modules.directory",
    "tgzr.orgs.modules.tasks",
    "tgzr.orgs.modules.jobs",
)
BLENDER_TEST_PACKAGES = ("tgzr.dcc.blender", "tgzr.dcc.core", "tgzr.edge.agent")
BLENDER_IMPORTS = (
    "tgzr.dcc.blender, tgzr.dcc.blender.example, tgzr.orgs.connect, tgzr.orgs.modules.tasks.contract, tgzr.libs.plugins,"
    " tgzr.libs.services"
)

# The packages that also run on native apps' embedded Python (V3-D61): Python 3.10 at most.
# ruff and pyright check their syntax with that target; only running them catches a newer API.
PY310_PACKAGES = (
    "tgzr.libs.services",
    "tgzr.orgs.contract",
    "tgzr.orgs.connect",
    "tgzr.libs.storage",
    "tgzr.edge.storage.ftp",
    "tgzr.edge.storage.s3",
    "tgzr.libs.s3",  # under tgzr.edge.storage.s3
    "tgzr.libs.naming",  # inside DCCs and native apps (V3-D64)
    "tgzr.edge.naming.typed",
    "tgzr.libs.entity_collections",  # inside DCCs and native apps (V3-D66)
)
# Installed editable with them (workspace packages they need, not on an index yet), their tests not run:
# the storage and naming modules' base install is their contract only (V3-D63, V3-D64).
PY310_EDITABLE = (
    "tgzr.orgs.modules.storage",
    "tgzr.orgs.modules.storage_ftp",
    "tgzr.orgs.modules.storage_s3",
    "tgzr.orgs.modules.naming",
    "tgzr.orgs.modules.entity_collections",  # its contract and fold (V3-D66)
)
PY310_TEST_DEPS = ("pytest", "pytest-asyncio", "pyftpdlib", "moto[s3,sts]")

CHECKS = ("workspace", "lint", "types", "skills", "schemas", "contracts", "docs", "py310", "test", "audit", "blender")
DEFAULT_CHECKS = ("workspace", "lint", "types", "skills", "schemas", "contracts", "docs", "py310", "test")


class CiError(Exception):
    """A check cannot run (not a tgzr.core checkout, a tool missing...): says what to do."""


Runner = Callable[[Sequence[str], Path, dict[str, str]], int]  # (argv, cwd, extra env) -> exit code


def subprocess_runner(argv: Sequence[str], cwd: Path, env: dict[str, str]) -> int:
    return subprocess.run(list(argv), cwd=cwd, env={**os.environ, **env}).returncode


@dataclass
class Check:
    """One check: its commands, run in order in the repository; the first failure stops it."""

    name: str
    description: str
    commands: list[list[str]] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    # Steps that are Python code, not commands (Blender's download): called with the runner.
    steps: list[Callable[[Runner], int]] = field(default_factory=list)


def find_repo(start: Path | None = None) -> Path:
    """The tgzr.core checkout containing ``start`` (default: the current folder)."""
    here = (start or Path.cwd()).resolve()
    for folder in (here, *here.parents):
        if (folder / "tools" / "release.py").is_file() and (folder / "packages").is_dir():
            return folder
    raise CiError(
        f"{here} is not in a tgzr.core checkout (no tools/release.py above it): cd into one, or give --repo-dir"
    )


def build_checks(
    repo: Path,
    *,
    slow: bool = False,
    require_pg: bool = True,
    pg_url: str = "",
    blender: Path | None = None,
    pytest_args: Sequence[str] = (),
) -> dict[str, Check]:
    """Every check, by name, for this checkout."""
    test_env = {"TGZR_REQUIRE_PG": "1"} if require_pg else {}
    if pg_url:
        test_env["TGZR_TEST_PG_URL"] = pg_url
    marker = "slow" if slow else "not slow"
    checks = [
        Check(
            "workspace",
            "the locked environment and the workspace's consistency (sources, sibling pins)",
            [["uv", "sync", "--all-packages", "--locked"], ["uv", "run", "python", "tools/release.py", "check"]],
        ),
        Check(
            "lint",
            "ruff check and ruff format --check",
            [["uvx", "ruff", "check"], ["uvx", "ruff", "format", "--check"]],
        ),
        Check("types", "pyright on every package", [["uv", "run", "pyright"]]),
        Check(
            "skills",
            "every skill (frontmatter, links, imports) and the synced copies at the root",
            [
                ["uv", "run", "tgzr.tools.devops", "skills", "check"],
                ["uv", "run", "tgzr.tools.devops", "skills", "sync", "--project-dir", ".", "--check"],
            ],
        ),
        Check(
            "schemas",
            "event JSON Schemas present and compatible (V3-D8)",
            [["uv", "run", "tgzr.orgs.org", "schemas", "check"]],
        ),
        Check(
            "contracts",
            "every module contract imports without its [org] extra (V3-D10)",
            [["uv", "run", "python", "tools/check_contracts.py"]],
        ),
        Check(
            "docs",
            "Markdown links in docs/ and every README",
            [["uv", "run", "--no-project", "python", "tools/check_links.py"]],
        ),
        Check(
            "py310",
            "the packages running inside native apps: their tests on Python 3.10 (V3-D61)",
            [py310_command()],
        ),
        Check(
            "test",
            f"pytest -m {marker!r} over every package, PostgreSQL variants included"
            + (" (required)" if require_pg else ""),
            [["uv", "run", "pytest", "-m", marker, "-q", *pytest_args]],
            env=test_env,
        ),
        Check(
            "audit",
            "pip-audit on the locked set",
            [
                [
                    "uv",
                    "export",
                    "--all-packages",
                    "--locked",
                    "--no-emit-workspace",
                    "--no-hashes",
                    "-o",
                    "build/requirements-audit.txt",
                ],
                # The export pins every package: audit those pins as they are (no install, no
                # resolution, which a package without wheels for uvx's newest Python would break).
                [
                    "uvx",
                    "--python",
                    "3.12",
                    "pip-audit",
                    "--strict",
                    "--no-deps",
                    "--disable-pip",
                    "-r",
                    "build/requirements-audit.txt",
                ],
            ],
        ),
        blender_check(repo, blender),
    ]
    return {c.name: c for c in checks}


def py310_command() -> list[str]:
    """pytest over :data:`PY310_PACKAGES` on Python 3.10, outside the workspace (whose
    environment is 3.12): the packages installed editable, without the root's pytest options."""
    cmd = ["uv", "run", "--no-project", "--isolated", "--python", "3.10"]
    for name in (*PY310_PACKAGES, *PY310_EDITABLE):
        cmd += ["--with-editable", f"packages/{name}"]
    for dep in PY310_TEST_DEPS:
        cmd += ["--with", dep]
    cmd += ["pytest", "-q", "-o", "addopts=", "-p", "no:cacheprovider"]
    cmd += ["--import-mode=importlib", *(f"packages/{name}/tests" for name in PY310_PACKAGES)]
    return cmd


def _say(text: str) -> None:
    print(text, flush=True)  # before the commands' own output


def run_checks(
    repo: Path,
    checks: Sequence[Check],
    *,
    keep_going: bool = False,
    runner: Runner = subprocess_runner,
    out: Callable[[str], None] = _say,
) -> list[str]:
    """Run ``checks`` in order; return the names of those that failed (``keep_going``: run them all)."""
    (repo / "build").mkdir(exist_ok=True)
    results: list[tuple[str, bool, float]] = []
    for check in checks:
        out(f"\n=== {check.name}: {check.description}")
        start = time.monotonic()
        ok = True
        for argv in check.commands:
            out("$ " + " ".join(argv))
            if runner(argv, repo, check.env) != 0:
                ok = False
                break
        if ok:
            for step in check.steps:
                if step(runner) != 0:
                    ok = False
                    break
        results.append((check.name, ok, time.monotonic() - start))
        if not ok and not keep_going:
            break
    out("\n=== summary")
    for name, ok, seconds in results:
        out(f"{'ok  ' if ok else 'FAIL'} {name} ({seconds:.0f} s)")
    skipped = [c.name for c in checks[len(results) :]]
    if skipped:
        out(f"not run (an earlier check failed; --keep-going runs them all): {', '.join(skipped)}")
    return [name for name, ok, _ in results if not ok]


# -- Blender ----------------------------------------------------------------------------


def blender_archive(version: str = BLENDER_VERSION, system: str | None = None) -> str:
    """The name of Blender's release archive for this computer."""
    system = system or platform.system()
    suffix = {"Linux": "linux-x64.tar.xz", "Windows": "windows-x64.zip"}.get(system)
    if suffix is None:
        raise CiError(f"no Blender check on {system}: give an installed Blender with --blender")
    return f"blender-{version}-{suffix}"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def expected_sha256(sums: str, archive: str) -> str:
    """The checksum of ``archive`` in Blender's ``.sha256`` file (``<sum>  <name>`` lines)."""
    for line in sums.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == archive:
            return parts[0].lower()
    raise CiError(f"{archive} is not listed in Blender's checksums")


def install_blender(repo: Path, version: str = BLENDER_VERSION) -> Path:
    """Blender ``version`` under ``.tools/blender`` (downloaded, checked and unpacked once);
    returns its executable."""
    folder = repo / ".tools" / "blender"
    found = _find_blender(folder, version)
    if found:
        return found
    archive = blender_archive(version)
    series = ".".join(version.split(".")[:2])
    base = f"https://download.blender.org/release/Blender{series}"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / archive
    print(f"downloading {base}/{archive}")
    urllib.request.urlretrieve(f"{base}/{archive}", target)  # noqa: S310 - a fixed https URL
    with urllib.request.urlopen(f"{base}/blender-{version}.sha256") as r:  # noqa: S310
        sums = r.read().decode()
    if _sha256(target) != expected_sha256(sums, archive):
        target.unlink()
        raise CiError(f"{archive}: the checksum does not match Blender's: download it again")
    if archive.endswith(".zip"):
        with zipfile.ZipFile(target) as z:
            z.extractall(folder)
    else:
        with tarfile.open(target) as t:
            t.extractall(folder, filter="data")
    target.unlink()
    found = _find_blender(folder, version)
    if not found:
        raise CiError(f"no Blender executable in {folder} after unpacking {archive}")
    return found


def _find_blender(folder: Path, version: str) -> Path | None:
    exe = "blender.exe" if sys.platform == "win32" else "blender"
    for candidate in sorted(folder.glob(f"blender-{version}-*/{exe}")):
        return candidate
    return None


def blender_check(repo: Path, blender: Path | None = None) -> Check:
    """Install the packages that run inside Blender with Blender's interpreter, import them
    there, then run the ``blender`` tests against it (dcc.md "Tests")."""

    def step(runner: Runner) -> int:
        exe = blender.resolve() if blender else install_blender(repo)
        probe = subprocess.run(
            [str(exe), "-b", "--factory-startup", "--python-expr", "import sys; print('PY=' + sys.executable)"],
            capture_output=True,
            text=True,
        )
        python = next((line[3:] for line in probe.stdout.splitlines() if line.startswith("PY=")), "")
        if not python:
            print(probe.stdout[-2000:], probe.stderr[-2000:])
            raise CiError(f"{exe} did not say where its Python is")
        with tempfile.TemporaryDirectory(prefix="tgzr-blender-site-") as site:
            # --no-sources: else uv installs the workspace dependencies as editable .pth links,
            # which a --target folder never loads.
            install = ["uv", "pip", "install", "--no-sources", "--target", site, "--python", python]
            install += [f"packages/{name}" for name in BLENDER_PACKAGES]
            print("$ " + " ".join(install), flush=True)
            if runner(install, repo, {}) != 0:
                return 1
            code = (
                f"import sys; sys.path.insert(0, {site!r}); import {BLENDER_IMPORTS}; print('imports ok', sys.version)"
            )
            imports = [str(exe), "-b", "--factory-startup", "--python-exit-code", "1", "--python-expr", code]
            print("$ blender: import the packages", flush=True)
            if runner(imports, repo, {}) != 0:
                return 1
        tests = ["uv", "run", "pytest", "-q", "-m", "blender", *(f"packages/{p}" for p in BLENDER_TEST_PACKAGES)]
        print("$ " + " ".join(tests), flush=True)
        return runner(tests, repo, {"TGZR_TEST_BLENDER": str(exe)})

    return Check(
        "blender",
        f"Blender {BLENDER_VERSION}: the packages install and import with its Python; the blender tests",
        steps=[step],
    )


def which(tool: str) -> str:
    """``tool`` on PATH, or an explicit error."""
    found = shutil.which(tool)
    if not found:
        raise CiError(f"{tool} is not installed (or not on PATH): install it first")
    return found

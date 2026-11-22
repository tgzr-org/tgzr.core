"""Resolving requirements for another machine.

A :class:`Target` is what uv can resolve for: a Python version and one of
uv's ``--python-platform`` targets (e.g. ``x86_64-unknown-linux-gnu``,
``aarch64-apple-darwin``, ``x86_64-pc-windows-msvc``). A full PEP 508 marker
environment is not accepted: uv could not honour it.

* :func:`merge` folds several sources' declarations into one requirement per
  package (specifiers intersected, extras united), skipping the ones whose
  markers do not apply to the target.
* :func:`resolve` runs ``uv pip compile`` for the target and returns every
  pinned version, transitive dependencies included.
"""

from __future__ import annotations

import glob
import platform
import re
import sys
import tempfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
from tgzr.libs.package_management.uv import run, uv_executable

_PY_VERSION = re.compile(r"^3\.\d{1,2}(\.\d{1,3})?$")
_PLATFORM = re.compile(r"^[a-z0-9_]+(-[a-z0-9_.]+)+$")

# Architecture prefix -> platform_machine, per OS family (what Python reports there).
_MACHINES = {
    "windows": {"x86_64": "AMD64", "aarch64": "ARM64", "i686": "x86"},
    "darwin": {"x86_64": "x86_64", "aarch64": "arm64"},
    "linux": {
        "x86_64": "x86_64",
        "aarch64": "aarch64",
        "i686": "i686",
        "riscv64": "riscv64",
        "armv7": "armv7l",
        "powerpc64le": "ppc64le",
        "s390x": "s390x",
    },
}


# What this Python reports (platform.machine(), normalized) -> uv's triple, per OS.
_CURRENT = {
    "windows": {
        "amd64": "x86_64-pc-windows-msvc",
        "x86_64": "x86_64-pc-windows-msvc",
        "arm64": "aarch64-pc-windows-msvc",
        "x86": "i686-pc-windows-msvc",
    },
    "darwin": {"arm64": "aarch64-apple-darwin", "aarch64": "aarch64-apple-darwin", "x86_64": "x86_64-apple-darwin"},
    "linux": {
        "x86_64": "x86_64-unknown-linux-{libc}",
        "amd64": "x86_64-unknown-linux-{libc}",
        "aarch64": "aarch64-unknown-linux-{libc}",
        "arm64": "aarch64-unknown-linux-{libc}",
    },
}


def _linux_libc() -> str:
    if platform.libc_ver()[0] == "glibc":
        return "gnu"
    return "musl" if glob.glob("/lib/ld-musl-*") else "gnu"


class TargetError(ValueError):
    pass


class ResolutionError(Exception):
    """uv could not resolve the set; ``str(e)`` is uv's message."""


@dataclass(frozen=True)
class Target:
    python_version: str  # "3.12" or "3.12.4"
    python_platform: str  # a uv target triple

    def __post_init__(self) -> None:
        if not _PY_VERSION.match(self.python_version):
            raise TargetError(f"invalid Python version {self.python_version!r} (expected e.g. '3.12')")
        if not _PLATFORM.match(self.python_platform):
            raise TargetError(
                f"invalid platform {self.python_platform!r} (expected a uv target such as "
                "'x86_64-unknown-linux-gnu', 'aarch64-apple-darwin' or 'x86_64-pc-windows-msvc')"
            )
        self._family()  # validates

    @classmethod
    def current(
        cls,
        *,
        machine: str | None = None,
        sys_platform: str | None = None,
        python_version: str | None = None,
        libc: str | None = None,
    ) -> Target:
        """This machine and Python (each part can be given, for tests).
        Raises :class:`TargetError` on a platform uv has no target for."""
        machine = (machine if machine is not None else platform.machine()).lower()
        sys_platform = sys_platform if sys_platform is not None else sys.platform
        if python_version is None:
            python_version = f"{sys.version_info.major}.{sys.version_info.minor}"
        if sys_platform == "win32":
            family = "windows"
        elif sys_platform == "darwin":
            family = "darwin"
        elif sys_platform.startswith("linux"):
            family = "linux"
        else:
            raise TargetError(f"no uv target for the operating system {sys_platform!r}")
        triple = _CURRENT[family].get(machine)
        if triple is None:
            raise TargetError(f"no uv target for the architecture {machine!r} on {sys_platform!r}")
        if family == "linux":
            if libc is None:
                libc = _linux_libc()
            triple = triple.format(libc=libc)
        return cls(python_version, triple)

    def _family(self) -> tuple[str, str]:
        arch, rest = self.python_platform.split("-", 1)
        if "windows" in rest:
            family = "windows"
        elif "apple-darwin" in rest:
            family = "darwin"
        elif "linux" in rest:
            family = "linux"
        else:
            raise TargetError(f"unknown operating system in platform {self.python_platform!r}")
        machine = _MACHINES[family].get(arch)
        if machine is None:
            raise TargetError(f"unknown architecture {arch!r} in platform {self.python_platform!r}")
        return family, machine

    def marker_environment(self) -> dict[str, str]:
        """The PEP 508 environment of a CPython on the target. Values a
        target cannot tell (``platform_release``, ``platform_version``) are
        empty, so markers on them never match by accident."""
        family, machine = self._family()
        full = self.python_version if self.python_version.count(".") == 2 else self.python_version + ".0"
        return {
            "implementation_name": "cpython",
            "implementation_version": full,
            "os_name": "nt" if family == "windows" else "posix",
            "platform_machine": machine,
            "platform_python_implementation": "CPython",
            "platform_release": "",
            "platform_system": {"windows": "Windows", "darwin": "Darwin", "linux": "Linux"}[family],
            "platform_version": "",
            "python_full_version": full,
            "python_version": ".".join(self.python_version.split(".")[:2]),
            "sys_platform": {"windows": "win32", "darwin": "darwin", "linux": "linux"}[family],
        }

    def applies(self, requirement: Requirement) -> bool:
        return requirement.marker is None or requirement.marker.evaluate(self.marker_environment())


@dataclass(frozen=True)
class Declared:
    """One requirement, and who declared it."""

    source: str
    requirement: Requirement


@dataclass
class Merged:
    name: str  # canonical
    specifier: SpecifierSet = field(default_factory=SpecifierSet)
    extras: set[str] = field(default_factory=set)
    sources: list[str] = field(default_factory=list)

    @property
    def requirement(self) -> Requirement:
        extras = f"[{','.join(sorted(self.extras))}]" if self.extras else ""
        return Requirement(f"{self.name}{extras}{self.specifier}")


def merge(declared: Iterable[Declared], target: Target) -> list[Merged]:
    """One :class:`Merged` per package, in first-declared order. Raises
    ``ValueError`` for a URL or path requirement: only index packages merge."""
    out: dict[str, Merged] = {}
    for d in declared:
        req = d.requirement
        if req.url:
            raise ValueError(f"{d.source}: {req} is a URL requirement; only index packages are allowed")
        if not target.applies(req):
            continue
        name = canonicalize_name(req.name)
        m = out.setdefault(name, Merged(name))
        m.specifier &= req.specifier
        m.extras |= set(req.extras)
        if d.source not in m.sources:
            m.sources.append(d.source)
    return list(out.values())


def resolve(
    requirements: Sequence[Requirement],
    target: Target,
    *,
    indexes: Sequence[str] = (),
    find_links: Sequence[str] = (),
) -> dict[str, str]:
    """Pinned versions (canonical name -> version) of the whole set for the
    target, transitive dependencies included. ``indexes`` are in priority
    order; uv's first-index strategy keeps a package on the first index that
    has it. ``find_links`` alone (no index) is for local wheel folders."""
    if not requirements:
        return {}
    if not indexes and not find_links:
        raise ResolutionError("no package index to resolve against")
    cmd = [
        uv_executable(),
        "pip",
        "compile",
        "-",
        "--python-version",
        target.python_version,
        "--python-platform",
        target.python_platform,
        "--no-header",
        "--no-annotate",
        "--quiet",
        "--no-config",
    ]
    if indexes:
        cmd += ["--default-index", indexes[0]]
        for url in indexes[1:]:
            cmd += ["--index", url]
    else:
        cmd.append("--no-index")
    for fl in find_links:
        cmd += ["--find-links", fl]
    with tempfile.TemporaryDirectory(prefix="tgzr-resolve-") as cwd:
        res = run(cmd, cwd=Path(cwd), input="\n".join(str(r) for r in requirements) + "\n")
    if res.returncode != 0:
        raise ResolutionError(res.stderr.strip() or res.stdout.strip() or f"uv exited with {res.returncode}")
    pins: dict[str, str] = {}
    for line in res.stdout.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        req = Requirement(line)
        specs = list(req.specifier)
        if len(specs) == 1 and specs[0].operator == "==":
            pins[canonicalize_name(req.name)] = specs[0].version
    return pins

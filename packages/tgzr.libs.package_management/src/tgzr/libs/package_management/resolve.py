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
* :func:`compile_lock` resolves a set into a :class:`LockFile`: a requirements
  file with hashes, content-addressed by its :func:`lock_hash` (V3-D19).
"""

from __future__ import annotations

import glob
import hashlib
import platform
import re
import subprocess
import sys
import tempfile
import zipfile
from base64 import urlsafe_b64encode
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version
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


def index_args(indexes: Sequence[str]) -> list[str]:
    """uv's options for ``indexes`` as every resolve and install here passes them: the
    first is ``--default-index`` (searched last), the others ``--index`` (searched
    first, in order). A lock resolved this way only installs the same way: uv keeps a
    package on the first index that has it, so another order can look for a pinned
    version on an index that lacks it. No index: ``--no-index`` (never PyPI)."""
    if not indexes:
        return ["--no-index"]
    args = ["--default-index", indexes[0]]
    for url in indexes[1:]:
        args += ["--index", url]
    return args


def resolve(
    requirements: Sequence[Requirement],
    target: Target,
    *,
    indexes: Sequence[str] = (),
    find_links: Sequence[str] = (),
    editables: Sequence[str | Path] = (),
) -> dict[str, str]:
    """Pinned versions (canonical name -> version) of the whole set for the
    target, transitive dependencies included. ``editables``: local project
    folders resolved with the set (``-e <folder>``): their dependencies are
    pinned, they are not (they install from their folder). ``indexes``: the first is uv's
    ``--default-index``, the others ``--index``; uv searches the ``--index``
    ones first, in order, and the default last, and keeps a package on the
    first index that has it (first-index strategy). So an org index listed
    after ``tgzr/beta`` wins for a package both have: installs pass the
    indexes the same way (:func:`index_args`). ``find_links`` alone (no index)
    is for local wheel folders."""
    if not requirements and not editables:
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
    cmd += index_args(indexes)
    for fl in find_links:
        cmd += ["--find-links", fl]
    with tempfile.TemporaryDirectory(prefix="tgzr-resolve-") as cwd:
        lines = [f"-e {Path(e).resolve()}" for e in editables] + [str(r) for r in requirements]
        res = run(cmd, cwd=Path(cwd), input="\n".join(lines) + "\n")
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


# -- locks (V3-D19) -------------------------------------------------------------------

LOCK_FORMAT = "tgzr-lock/1"


@dataclass(frozen=True)
class LockFile:
    """A pip-compatible requirements file with hashes, for one target.

    ``text`` starts with a comment header (format, spec hash, target, indexes,
    provided set, uv version), then one entry per package (``name==version``
    and its ``--hash`` lines). ``lock_hash`` is the sha256 of
    :func:`normalize_lock` of the text, which leaves out the header lines that
    do not change what gets installed (spec hash, uv version): two specs
    resolving to the same packages share one lock.
    """

    text: str
    lock_hash: str
    target: Target
    pins: dict[str, str]  # canonical name -> version (provided packages excluded)
    indexes: tuple[str, ...] = ()
    provided: dict[str, str] = field(default_factory=dict)
    spec_hash: str = ""
    uv_version: str = ""


# Header keys that do not change what gets installed: not part of the lock hash.
_UNHASHED_HEADER = ("spec-hash", "uv-version")


def _entries(text: str) -> list[str]:
    """Logical lines: backslash continuations joined, whitespace collapsed, blanks dropped."""
    out: list[str] = []
    buf = ""
    for raw in text.replace("\r\n", "\n").split("\n"):
        line = raw.strip()
        if buf:
            line = buf + " " + line
            buf = ""
        if line.endswith("\\"):
            buf = line[:-1].strip()
            continue
        if line:
            out.append(" ".join(line.split()))
    if buf:
        out.append(buf)
    return out


def normalize_lock(text: str) -> str:
    """The text a lock hash is computed from: logical lines (LF, continuations
    joined, no blank lines), without the header lines that do not change the
    environment (spec hash, uv version)."""
    out: list[str] = []
    for entry in _entries(text):
        if entry.startswith("#"):
            key = entry[1:].strip().split(":", 1)[0].strip()
            if key in _UNHASHED_HEADER:
                continue
        out.append(entry)
    return "\n".join(out) + "\n"


def lock_hash(text: str) -> str:
    """sha256 (hex) of :func:`normalize_lock` of ``text``."""
    return hashlib.sha256(normalize_lock(text).encode()).hexdigest()


def _uv_version() -> str:
    res = run([uv_executable(), "--version"])
    return res.stdout.strip().removeprefix("uv ").split(" ", 1)[0] if res.returncode == 0 else ""


def placeholder_wheel(folder: Path, name: str, version: str) -> Path:
    """A metadata-only ``name-version-py3-none-any.whl`` (V3-D57): it lets uv resolve a
    DCC's bundled package at its version without the index carrying it. No dependencies:
    what the DCC bundles works inside it. Never installed (provided names leave the lock)."""
    dist = re.sub(r"[-_.]+", "_", canonicalize_name(name))
    info = f"{dist}-{version}.dist-info"
    files = {
        f"{info}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n",
        f"{info}/WHEEL": "Wheel-Version: 1.0\nGenerator: tgzr-placeholder\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    record = []
    for path, content in files.items():
        digest = urlsafe_b64encode(hashlib.sha256(content.encode()).digest()).rstrip(b"=").decode()
        record.append(f"{path},sha256={digest},{len(content.encode())}")
    files[f"{info}/RECORD"] = "\n".join([*record, f"{info}/RECORD,,"]) + "\n"
    wheel = folder / f"{dist}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as z:
        for path, content in files.items():
            z.writestr(path, content)
    return wheel


def compile_lock(
    requirements: Sequence[Requirement | str],
    target: Target,
    *,
    indexes: Sequence[str] = (),
    constraints: Sequence[Requirement | str] = (),
    provided: Mapping[str, str] | None = None,
    spec_hash: str = "",
    find_links: Sequence[str] = (),
    timeout: float | None = 120.0,
) -> LockFile:
    """Resolve ``requirements`` for ``target`` with ``uv pip compile
    --generate-hashes`` and return the lock.

    * ``indexes`` are in priority order (the first is uv's default index);
      ``find_links`` alone is for local wheel folders.
    * ``constraints`` go to ``--constraint``: they narrow versions but never
      add a package.
    * ``provided`` (name -> version) are distributions the interpreter already
      has (a DCC's bundled packages): pinned with ``--constraint`` at their
      version, then removed from the lock, since they must never be installed.
      The index need not carry those versions: each one is offered to uv as a
      placeholder wheel (:func:`placeholder_wheel`, ``--find-links``, V3-D57).

    Raises :class:`ResolutionError` with uv's message when the set does not
    resolve (or uv fails or times out), :class:`UvNotFound` without uv.
    """
    provided = {canonicalize_name(k): v for k, v in (provided or {}).items()}
    reqs = [r if isinstance(r, Requirement) else Requirement(r) for r in requirements]
    for r in reqs:
        if r.url:
            raise ValueError(f"{r} is a URL requirement; only index packages are allowed")
    if not indexes and not find_links:
        raise ResolutionError("no package index to resolve against")
    uv = uv_executable()
    uv_version = _uv_version()
    header = [
        f"# {LOCK_FORMAT}",
        f"# spec-hash: {spec_hash}",
        f"# target: {target.python_version} {target.python_platform}",
        f"# indexes: {' '.join(indexes)}",
        "# provided: " + " ".join(f"{k}=={v}" for k, v in sorted(provided.items())),
        f"# uv-version: {uv_version}",
    ]
    body: list[str] = []
    pins: dict[str, str] = {}
    if reqs:
        cmd = [
            uv,
            "pip",
            "compile",
            "requirements.in",
            "--generate-hashes",
            "--python-version",
            target.python_version,
            "--python-platform",
            target.python_platform,
            "--no-header",
            "--no-annotate",
            "--quiet",
            "--no-config",
            "--no-progress",
        ]
        cmd += index_args(indexes)
        for fl in find_links:
            cmd += ["--find-links", fl]
        cons = [str(c) for c in constraints] + [f"{k}=={v}" for k, v in sorted(provided.items())]
        with tempfile.TemporaryDirectory(prefix="tgzr-lock-") as tmp:
            cwd = Path(tmp)
            (cwd / "requirements.in").write_text("\n".join(str(r) for r in reqs) + "\n", encoding="utf-8")
            if cons:
                (cwd / "constraints.txt").write_text("\n".join(cons) + "\n", encoding="utf-8")
                cmd += ["--constraint", "constraints.txt"]
            if provided:
                folder = cwd / "provided"
                folder.mkdir()
                for name, version in sorted(provided.items()):
                    try:
                        Version(version)
                    except InvalidVersion:
                        continue  # no wheel can carry it: the pin alone (uv says why if it matters)
                    placeholder_wheel(folder, name, version)
                cmd += ["--find-links", str(folder)]
            try:
                res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
            except subprocess.TimeoutExpired:
                raise ResolutionError(f"uv pip compile did not finish within {timeout:g} s") from None
        if res.returncode != 0:
            raise ResolutionError(res.stderr.strip() or res.stdout.strip() or f"uv exited with {res.returncode}")
        for entry in _entries(res.stdout):
            if entry.startswith(("#", "-")):
                continue
            parts = entry.split(" --hash=")
            req = Requirement(parts[0])
            name = canonicalize_name(req.name)
            if name in provided:
                continue  # already in the interpreter
            specs = list(req.specifier)
            if len(specs) == 1 and specs[0].operator == "==":
                pins[name] = specs[0].version
            body.append(" \\\n".join([parts[0]] + [f"    --hash={h}" for h in parts[1:]]))
    text = "\n".join(header + body) + "\n"
    return LockFile(
        text=text,
        lock_hash=lock_hash(text),
        target=target,
        pins=pins,
        indexes=tuple(indexes),
        provided=provided,
        spec_hash=spec_hash,
        uv_version=uv_version,
    )

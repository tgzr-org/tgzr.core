"""Standalone virtual environments (not uv projects), managed with ``uv pip``.

The edge keeps one per org (D48): created with :func:`create_venv`, filled
with exact pins by :func:`pip_install`, read back with :func:`pip_list`.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from pathlib import Path

from packaging.utils import canonicalize_name
from tgzr.libs.package_management.uv import run, uv_executable


class VenvError(Exception):
    """uv failed; ``str(e)`` holds its message."""


def venv_python(path: Path) -> Path:
    """The interpreter of the virtual environment at ``path``."""
    path = Path(path)
    return path / "Scripts" / "python.exe" if sys.platform == "win32" else path / "bin" / "python"


def _check(res: object, what: str) -> None:
    if res.returncode != 0:  # type: ignore[attr-defined]
        msg = (res.stderr or res.stdout or "").strip()  # type: ignore[attr-defined]
        raise VenvError(f"{what} failed: {msg or f'uv exited with {res.returncode}'}")  # type: ignore[attr-defined]


def create_venv(path: Path, python: str | Path) -> Path:
    """Create a virtual environment at ``path`` (which must not exist) for
    ``python`` (an interpreter path or a version uv can find). Returns its
    interpreter."""
    path = Path(path)
    if path.exists():
        raise VenvError(f"{path} already exists")
    res = run([uv_executable(), "venv", str(path), "--python", str(python), "--no-config", "--quiet"])
    _check(res, "uv venv")
    return venv_python(path)


def pip_install(
    python: Path,
    requirements: Sequence[str],
    *,
    indexes: Sequence[str] = (),
    find_links: Sequence[str | Path] = (),
    editables: Sequence[str | Path] = (),
    no_index: bool = False,
) -> None:
    """Install ``requirements`` (and ``editables``, local project folders) into
    the environment of ``python``. ``indexes``: the first is uv's default index
    and the others come before it (see ``resolve.index_args``); without any, uv's default index (PyPI) is used,
    unless ``no_index`` (then only ``find_links`` and editables)."""
    if not requirements and not editables:
        return
    cmd = [uv_executable(), "pip", "install", "--python", str(python), "--no-config", "--quiet"]
    if no_index:
        cmd.append("--no-index")
    elif indexes:
        cmd += ["--default-index", indexes[0]]
        for url in indexes[1:]:
            cmd += ["--index", url]
    for fl in find_links:
        cmd += ["--find-links", str(fl)]
    for e in editables:
        cmd += ["--editable", str(e)]
    cmd += list(requirements)
    _check(run(cmd), "uv pip install")


def pip_list(python: Path) -> dict[str, str]:
    """Installed distributions of the environment of ``python``: canonical
    name -> version."""
    res = run([uv_executable(), "pip", "list", "--python", str(python), "--format", "json", "--no-config", "--quiet"])
    _check(res, "uv pip list")
    try:
        rows = json.loads(res.stdout or "[]")
    except ValueError as e:
        raise VenvError(f"uv pip list returned invalid JSON: {e}") from e
    return {canonicalize_name(r["name"]): r["version"] for r in rows}

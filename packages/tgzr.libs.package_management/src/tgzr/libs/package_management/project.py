"""uv projects: snapshot ``pyproject.toml``/``uv.lock`` before a change, restore on failure."""

from __future__ import annotations

from pathlib import Path

from tgzr.libs.package_management.uv import run, uv_executable

PROJECT_FILES = ("pyproject.toml", "uv.lock")


class ProjectSnapshot:
    """The project files as they were when created. :meth:`restore` writes
    them back (removing a file that did not exist) and re-syncs the
    environment with ``uv sync``."""

    def __init__(self, project: Path):
        self.project = Path(project)
        self.files: dict[str, bytes | None] = {}
        for name in PROJECT_FILES:
            p = self.project / name
            self.files[name] = p.read_bytes() if p.exists() else None

    def restore(self, *, sync: bool = True) -> None:
        for name, data in self.files.items():
            p = self.project / name
            if data is None:
                p.unlink(missing_ok=True)
            else:
                p.write_bytes(data)
        if sync:
            run([uv_executable(), "sync", "--project", str(self.project)], self.project)

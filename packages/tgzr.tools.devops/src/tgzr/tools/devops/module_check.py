"""``tgzr.tools.devops module check``: a module's contract imports without the org.

api.md "Module contracts" (V3-D10): the base install of an org module package
is its **contract** (``<package>/contract.py``), which NiceApps, reactors and native
plugins import; the org installs ``<name>[org]``. This command installs the
project **without** its extras in a throwaway environment (``uv run
--isolated --no-project --with <project>``) and imports the contract there,
failing if it pulls in ``tgzr.orgs.org``, SQLAlchemy or FastAPI.

The tgzr.core repository runs the same check over its own modules with
``tools/check_contracts.py`` (``tgzr.tools.devops ci contracts``).
"""

from __future__ import annotations

import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path

__all__ = ["ModuleCheckError", "ModuleCheckResult", "check_module_project", "contract_module_name"]

FORBIDDEN = ("tgzr.orgs.org", "sqlalchemy", "fastapi")


class ModuleCheckError(Exception):
    """The project is not an org module package with a contract; the message says why."""


@dataclass(frozen=True)
class ModuleCheckResult:
    contract: str
    ok: bool
    output: str


def contract_module_name(project_dir: Path) -> str:
    """``<import package>.contract`` for the project's distribution (src layout or flat)."""
    pyproject = project_dir / "pyproject.toml"
    if not pyproject.is_file():
        raise ModuleCheckError(f"{project_dir} has no pyproject.toml: run this in your module project")
    name = str(tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["name"])
    candidates = [name.replace("-", "_"), name.replace("-", "_").replace(".", "/")]
    for root in (project_dir / "src", project_dir):
        for c in candidates:
            pkg = root / c
            if (pkg / "contract.py").is_file() or (pkg / "contract" / "__init__.py").is_file():
                return c.replace("/", ".") + ".contract"
    raise ModuleCheckError(
        f"{name}: no contract.py found next to the package's __init__.py; a module package keeps its "
        "commands', queries' and events' models in contract.py (see the tgzr-org-module skill)"
    )


def check_module_project(project_dir: Path, *, uv: str = "uv") -> ModuleCheckResult:
    project_dir = project_dir.expanduser().resolve()
    contract = contract_module_name(project_dir)
    code = (
        "import sys, importlib\n"
        f"importlib.import_module({contract!r})\n"
        f"bad = [m for m in {FORBIDDEN!r} if m in sys.modules]\n"
        "if bad:\n"
        "    sys.exit('the contract imports ' + ', '.join(bad) + ': keep it to pydantic and tgzr.orgs.contract')\n"
        "print('ok')\n"
    )
    proc = subprocess.run(
        [uv, "run", "--isolated", "--no-project", "--with", str(project_dir), "python", "-I", "-c", code],
        capture_output=True,
        text=True,
    )
    out = (proc.stdout + proc.stderr).strip()
    return ModuleCheckResult(contract, proc.returncode == 0, out)

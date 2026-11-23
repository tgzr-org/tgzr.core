"""tgzr.tools.devops module check (api.md: a module's contract imports without the org)."""

from __future__ import annotations

from pathlib import Path

import pytest
from tgzr.tools.devops.module_check import ModuleCheckError, check_module_project, contract_module_name

REPO = Path(__file__).resolve().parents[3]


def _project(tmp_path: Path, name: str, contract: str | None) -> Path:
    (tmp_path / "pyproject.toml").write_text(f'[project]\nname = "{name}"\nversion = "1.0"\n')
    pkg = tmp_path / "src" / name.replace(".", "/").replace("-", "_")
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    if contract is not None:
        (pkg / "contract.py").write_text(contract)
    return tmp_path


def test_finds_the_contract_module(tmp_path):
    assert contract_module_name(_project(tmp_path, "acme.tickets", "")) == "acme.tickets.contract"


def test_refuses_a_project_without_a_contract(tmp_path):
    with pytest.raises(ModuleCheckError, match="no contract.py"):
        contract_module_name(_project(tmp_path, "acme.tickets", None))
    with pytest.raises(ModuleCheckError, match="no pyproject.toml"):
        contract_module_name(tmp_path / "nowhere")


@pytest.mark.slow
def test_a_first_party_module_passes():
    result = check_module_project(REPO / "packages" / "tgzr.orgs.modules.directory")
    assert result.ok, result.output


@pytest.mark.slow
def test_a_contract_importing_the_server_fails(tmp_path):
    project = _project(tmp_path, "acme_bad", "import sqlalchemy\n")
    (project / "pyproject.toml").write_text(
        '[project]\nname = "acme_bad"\nversion = "1.0"\ndependencies = ["sqlalchemy"]\n'
        '[build-system]\nrequires = ["hatchling"]\nbuild-backend = "hatchling.build"\n'
        '[tool.hatch.build.targets.wheel]\npackages = ["src/acme_bad"]\n'
    )
    result = check_module_project(project)
    assert not result.ok and "sqlalchemy" in result.output

"""tools/check_contracts.py: which packages it checks, and (slow) a real run."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load():
    spec = importlib.util.spec_from_file_location("check_contracts", ROOT / "tools" / "check_contracts.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_contracts"] = module  # dataclasses look their module up
    spec.loader.exec_module(module)
    return module


cc = _load()


def _package(root: Path, dist: str, contract: str | None = None) -> None:
    pkg = root / "packages" / dist
    pkg.mkdir(parents=True)
    (pkg / "pyproject.toml").write_text(f'[project]\nname = "{dist}"\n', encoding="utf-8")
    src = pkg / "src" / Path(*dist.split("."))
    src.mkdir(parents=True)
    (src / "__init__.py").write_text("", encoding="utf-8")
    if contract == "file":
        (src / "contract.py").write_text("", encoding="utf-8")
    elif contract == "package":
        (src / "contract").mkdir()
        (src / "contract" / "__init__.py").write_text("", encoding="utf-8")


def test_discovery_selects_contract_and_module_packages(tmp_path: Path):
    _package(tmp_path, "tgzr.orgs.contract")
    _package(tmp_path, "tgzr.orgs.modules.tasks", contract="file")
    _package(tmp_path, "tgzr.orgs.modules.messages", contract="package")
    _package(tmp_path, "tgzr.orgs.modules.directory")
    _package(tmp_path, "tgzr.orgs.org", contract="file")
    _package(tmp_path, "tgzr.libs.nice")
    (tmp_path / "packages" / "broken").mkdir()
    (tmp_path / "packages" / "broken" / "pyproject.toml").write_text("not toml [", encoding="utf-8")

    found = {t.distribution: t.contract_module for t in cc.discover(tmp_path)}
    assert found == {
        "tgzr.orgs.contract": "tgzr.orgs.contract",
        "tgzr.orgs.modules.directory": None,
        "tgzr.orgs.modules.messages": "tgzr.orgs.modules.messages.contract",
        "tgzr.orgs.modules.tasks": "tgzr.orgs.modules.tasks.contract",
    }
    assert [t.distribution for t in cc.discover(tmp_path)] == sorted(found)


def test_discovery_in_this_repository():
    targets = {t.distribution: t for t in cc.discover(ROOT)}
    assert targets["tgzr.orgs.contract"].contract_module == "tgzr.orgs.contract"
    assert targets["tgzr.orgs.contract"].path == ROOT / "packages" / "tgzr.orgs.contract"
    assert {"tgzr.orgs.modules.tasks", "tgzr.orgs.modules.directory"} <= set(targets)
    assert "tgzr.orgs.org" not in targets


def test_unknown_distribution_is_refused(capsys: pytest.CaptureFixture[str]):
    assert cc.main(["tgzr.orgs.org"]) == 2
    assert "not a contract package" in capsys.readouterr().err


@pytest.mark.slow
def test_contract_package_imports_in_a_clean_venv():
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "check_contracts.py"), "tgzr.orgs.contract"],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ok   tgzr.orgs.contract" in result.stdout

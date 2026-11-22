"""Repository-wide checks: workspace consistency and test layout."""

from __future__ import annotations

import importlib.util
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses look their module up
    spec.loader.exec_module(module)
    return module


def test_workspace_is_consistent():
    release = _load("release")
    assert release.check(ROOT) == []


def test_no_tests_package_init():
    """``tests/__init__.py`` would make every package's tests the same ``tests`` package."""
    found = sorted(p.relative_to(ROOT).as_posix() for p in ROOT.glob("packages/*/tests/__init__.py"))
    assert found == []


def test_test_helper_modules_have_unique_names():
    """Helpers (non-test, non-conftest modules) are imported by name from every tests/ folder."""
    owners: dict[str, list[str]] = defaultdict(list)
    for py in ROOT.glob("packages/*/tests/*.py"):
        if py.name.startswith("test_") or py.name == "conftest.py":
            continue
        owners[py.stem].append(py.parent.parent.name)
    clashes = {name: pkgs for name, pkgs in owners.items() if len(pkgs) > 1}
    assert clashes == {}, f"rename these helpers with a package prefix: {clashes}"

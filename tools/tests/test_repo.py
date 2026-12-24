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


def test_every_package_the_hub_lists_has_hub_data():
    """The hub lists apps and looks by their entry points, and org modules and reactors when
    they ship hub data (V3-D42). A tgzr.core package with such an entry point must have a
    tgzr_hub_data.toml with a title and a tagline, or be named here as not advertised (a
    library holding a module as a side part showed as "Core", an org module)."""
    import tomllib

    from tgzr.libs.package_management.catalog import KIND_GROUPS, PRODUCT_KINDS, parse_hub_data

    not_advertised: dict[str, str] = {  # package -> why
        "tgzr.libs.storage": "a library; its service package serves scripts, the Storage app is on the hub",
        "tgzr.libs.naming": "a library installed by the naming module; its service package serves every runtime",
        "tgzr.libs.entity_collections": "a library; its service package serves scripts and native apps, the Collections app is on the hub",
        "tgzr.libs.app_ui": "a library; its service package serves scripts (AppUI's headless implementation)",
        "tgzr.edge.native_apps.blender_appui": "installed inside Blender by Native Apps with the code using it, never on the desktop",
        "tgzr.edge.native_apps.blender_ui": "deprecated name of blender_appui: installed inside Blender by Native Apps with the code using it, never on the desktop",
    }
    problems = []
    for pyproject in sorted((ROOT / "packages").glob("*/pyproject.toml")):
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        name = data["project"]["name"]
        groups = data["project"].get("entry-points", {})
        if not any(KIND_GROUPS.get(g) in PRODUCT_KINDS for g in groups) or name in not_advertised:
            continue
        hub_files = list((pyproject.parent / "src").rglob("tgzr_hub_data.toml"))
        if len(hub_files) != 1:
            problems.append(f"{name}: {len(hub_files)} tgzr_hub_data.toml (one needed, or list it as not advertised)")
            continue
        hub = parse_hub_data(hub_files[0].read_text(encoding="utf-8"))
        if not hub.title or not hub.tagline:
            problems.append(f"{name}: its hub data needs a title and a tagline")
    assert not problems, "\n".join(problems)


def test_the_hub_data_matches_the_code():
    """Each app's or extension's hub data lists the services, actions and action contexts its
    code declares (V3-D43, V3-D59: written by `tgzr.tools.devops hub-data sync`, never by hand)."""
    import tomllib

    from tgzr.libs.package_management.catalog import CatalogEntry, parse_hub_data
    from tgzr.tools.devops.hub_data import CODE_GROUPS, code_differences, code_facts

    problems = []
    for pyproject in sorted((ROOT / "packages").glob("*/pyproject.toml")):
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        if not set(CODE_GROUPS) & set(data["project"].get("entry-points", {})):
            continue
        name = data["project"]["name"]
        hub_files = list((pyproject.parent / "src").rglob("tgzr_hub_data.toml"))
        if not hub_files:
            continue  # not on the hub (a library's service package)
        hub = parse_hub_data(hub_files[0].read_text(encoding="utf-8"))
        entry = CatalogEntry(
            name=name,
            distribution=name,
            version="0",
            key=name,
            title=name,
            services_provided=hub.services.provides,
            services_required=hub.services.requires,
            actions=hub.actions,
            action_contexts=hub.action_contexts,
        )
        problems += [f"{name}: {p}" for p in code_differences(code_facts(name), entry)]
    assert not problems, "\n".join(problems) + "\nrun: uv run tgzr.tools.devops hub-data sync --project-dir <package>"

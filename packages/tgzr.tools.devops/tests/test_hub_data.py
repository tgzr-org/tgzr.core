"""hub-data init and check (D70)."""

from __future__ import annotations

from pathlib import Path

import pytest
from tgzr.tools.devops.cli import main
from tgzr.tools.devops.hub_data import HubDataError, check_project, init_hub_data, package_dir

PYPROJECT = """[project]
name = "acme.notes"
version = "1.0"
description = "Notes for the team"
readme = "README.md"

[project.entry-points."tgzr.edge.nice_client.plugins"]
notes = "acme.notes:NotesPlugin"

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/acme"]
"""


def project(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text(PYPROJECT)
    (tmp_path / "README.md").write_text("# acme.notes\n\nShared notes.\n")
    pkg = tmp_path / "src" / "acme" / "notes"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    return tmp_path


def test_init_writes_next_to_the_entry_point_module(tmp_path):
    p = project(tmp_path)
    assert package_dir(p) == p / "src" / "acme" / "notes"
    path = init_hub_data(p)
    assert path == p / "src" / "acme" / "notes" / "tgzr_hub_data.toml"
    text = path.read_text()
    assert 'title = "Notes"' in text and 'tagline = "Notes for the team"' in text
    assert (path.parent / "hub_assets").is_dir()
    with pytest.raises(HubDataError, match="exists"):
        init_hub_data(p)


def test_init_needs_an_entry_point(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "lib"\n')
    with pytest.raises(HubDataError, match="no app or branding entry point"):
        package_dir(tmp_path)


@pytest.mark.slow
def test_check_builds_and_reads_the_wheel(tmp_path, capsys):
    p = project(tmp_path)
    report = check_project(p)
    assert report.entry.title == "acme.notes" and report.sources["title"] == "fallback"
    assert report.problems == [] and any("no tgzr_hub_data.toml" in n for n in report.notes)

    path = init_hub_data(p)
    path.write_text(path.read_text().replace('topics = ["other"]', 'topics = ["games"]'))
    with pytest.raises(SystemExit) as e:
        main(["hub-data", "check", "--project-dir", str(p)])
    assert e.value.code == 1
    out = capsys.readouterr().out
    assert "PROBLEM:" in out and "unknown topics" in out


def test_services_come_from_the_code():
    """An installed app's services, as the hub data must list them (V3-D43)."""
    from tgzr.tools.devops.hub_data import code_services

    widget = code_services("tgzr.edge.nice_apps.example_motd_widget")
    assert list(widget["requires"]) == ["tgzr.edge.nice_apps.example_motd.service.MotdService"]
    assert widget["provides"] == {}
    base = code_services("tgzr.edge.nice_apps.example_motd")
    assert list(base["provides"]) == ["tgzr.edge.nice_apps.example_motd.service.MotdService"]


def test_differences_between_hub_data_and_code():
    from tgzr.libs.package_management.catalog import CatalogEntry
    from tgzr.tools.devops.hub_data import services_differences

    entry = CatalogEntry(
        name="x", distribution="x", version="1", key="k", title="X", services_required={"acme.Old": "Old"}
    )
    code = {"provides": {}, "requires": {"acme.New": "New"}}
    [problem] = services_differences(code, entry)
    assert "acme.New" in problem and "acme.Old" in problem and "hub-data sync" in problem
    entry.services_required = {"acme.New": "A reworded title"}  # titles are the publisher's
    assert services_differences(code, entry) == []


def test_sync_writes_the_services_and_keeps_titles(tmp_path, monkeypatch):
    from tgzr.tools.devops import hub_data

    project = tmp_path / "proj"
    pkg = project / "src" / "acme_app"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (project / "pyproject.toml").write_text(
        '[project]\nname = "acme-app"\nversion = "1"\n'
        '[project.entry-points."tgzr.edge.nice_client.plugins"]\nacme = "acme_app:Plugin"\n'
    )
    (pkg / "tgzr_hub_data.toml").write_text(
        '# keep me\ntitle = "Acme"\n[services.requires]\n"acme.Kept" = "My own words"\n"acme.Gone" = "x"\n'
    )
    found = {"provides": {"acme.Made": "Doc title"}, "requires": {"acme.Kept": "Doc title"}}
    monkeypatch.setattr(hub_data, "project_services", lambda project: found)
    path, _ = hub_data.sync_hub_data(project)
    text = path.read_text()
    assert "# keep me" in text and '"acme.Kept" = "My own words"' in text and "acme.Gone" not in text
    assert '"acme.Made" = "Doc title"' in text

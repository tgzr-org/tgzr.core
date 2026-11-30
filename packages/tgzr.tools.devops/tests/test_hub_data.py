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
    from tgzr.tools.devops.hub_data import code_facts

    widget = code_facts("tgzr.edge.nice_apps.example_motd_widget")
    assert list(widget["requires"]) == ["tgzr.edge.nice_apps.example_motd.service.MotdService"]
    assert widget["provides"] == {}
    base = code_facts("tgzr.edge.nice_apps.example_motd")
    assert list(base["provides"]) == ["tgzr.edge.nice_apps.example_motd.service.MotdService"]


def test_actions_and_contexts_come_from_the_code():
    """The entity browser's contexts and its own action, as the hub data must list them (V3-D59)."""
    from tgzr.tools.devops.hub_data import code_facts

    eb = code_facts("tgzr.edge.nice_apps.entity_browser")
    assert eb["action_contexts"]["entity_browser.detail_pane"] == {
        "title": eb["action_contexts"]["entity_browser.detail_pane"]["title"],
        "kind": "toolbar",
        "item": "EntityRef",
        "selection": "none",
    }
    assert "entity_browser.entity_menu" in eb["action_contexts"]
    assert eb["actions"]["entity_browser.use_as_context"]["contexts"]


def test_action_and_service_packages_come_from_the_code(monkeypatch):
    """Packages without an app: their actions and services (V3-D59)."""
    from importlib import metadata

    from tgzr.edge.nice_client.actions import ActionPackage, action
    from tgzr.libs.services import Provide, Service, ServicePackage
    from tgzr.tools.devops.hub_data import code_facts

    @action("submit", title="Submit render", contexts=["entity_browser.*"])
    def submit(ctx):
        return None

    class Naming(Service):
        """Names files the studio's way."""

    class StudioNaming(Naming):
        pass

    packages = {
        "acme:actions": ActionPackage("acme_farm", actions=[submit]),
        "acme:services": ServicePackage("acme_naming", provides=(Provide(Naming, StudioNaming),)),
    }

    class EP:
        def __init__(self, group, value):
            self.group, self.value = group, value

        def load(self):
            return packages[self.value]

    class Dist:
        entry_points = [EP("tgzr.edge.actions", "acme:actions"), EP("tgzr.edge.services", "acme:services")]

    monkeypatch.setattr(metadata, "distribution", lambda name: Dist())
    found = code_facts("acme")
    assert found["actions"] == {"acme_farm.submit": {"title": "Submit render", "contexts": ["entity_browser.*"]}}
    assert list(found["provides"].values()) == ["Names files the studio's way"]


def test_differences_between_hub_data_and_code():
    from tgzr.libs.package_management.catalog import CatalogEntry, HubAction, HubActionContext
    from tgzr.tools.devops.hub_data import code_differences as services_differences

    entry = CatalogEntry(
        name="x", distribution="x", version="1", key="k", title="X", services_required={"acme.Old": "Old"}
    )
    code = {"provides": {}, "requires": {"acme.New": "New"}}
    [problem] = services_differences(code, entry)
    assert "acme.New" in problem and "acme.Old" in problem and "hub-data sync" in problem
    entry.services_required = {"acme.New": "A reworded title"}  # titles are the publisher's
    assert services_differences(code, entry) == []
    code["actions"] = {"acme.go": {"title": "Go", "contexts": ["eb.*"]}}
    code["action_contexts"] = {"acme.bar": {"title": "", "kind": "toolbar", "item": "", "selection": "none"}}
    entry.actions = {"acme.go": HubAction(title="Go!", contexts=["eb.detail"])}
    actions, contexts = services_differences(code, entry)
    assert "changed: ['acme.go']" in actions and "acme.bar" in contexts and "action contexts" in contexts
    entry.action_contexts = {"acme.bar": HubActionContext(title="Bar")}
    [problem] = services_differences(code, entry)
    assert problem.startswith("the hub data's actions") and "changed: ['acme.go']" in problem
    entry.actions["acme.go"].contexts = ["eb.*"]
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
    (pkg / "tgzr_hub_data.toml").write_text(
        (pkg / "tgzr_hub_data.toml").read_text() + '[actions."acme.go"]\ntitle = "Go, my words"\ncontexts = ["x.*"]\n'
        '[actions."acme.old"]\ntitle = "Old"\ncontexts = ["x.*"]\n'
    )
    found = {
        "provides": {"acme.Made": "Doc title"},
        "requires": {"acme.Kept": "Doc title"},
        "actions": {"acme.go": {"title": "Go", "contexts": ["eb.*"]}, "acme.new": {"title": "New", "contexts": ["*"]}},
        "action_contexts": {"acme.bar": {"title": "", "kind": "menu", "item": "EntityRef", "selection": "one"}},
    }
    monkeypatch.setattr(hub_data, "project_facts", lambda project: found)
    path, _ = hub_data.sync_hub_data(project)
    text = path.read_text()
    assert "# keep me" in text and '"acme.Kept" = "My own words"' in text and "acme.Gone" not in text
    assert '"acme.Made" = "Doc title"' in text
    import tomllib

    from tgzr.libs.package_management.catalog import HubData

    data = HubData.model_validate(tomllib.loads(text))  # the hub reads what sync wrote
    assert data.actions["acme.go"].title == "Go, my words" and data.actions["acme.go"].contexts == ["eb.*"]
    assert set(data.actions) == {"acme.go", "acme.new"}  # acme.old is gone
    bar = data.action_contexts["acme.bar"]
    assert (bar.kind, bar.item, bar.selection, bar.title) == ("menu", "EntityRef", "one", "")

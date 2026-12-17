"""Processes in the client (NiceGUI's user simulation), against a fake agent: the org's runs in a
list, the selected one's facts, actions and output, Stop after a confirmation."""

from __future__ import annotations

import importlib
from importlib.metadata import entry_points

import pytest
from nc_helpers import FakeAgent, client_runtime
from nicegui import ui
from nicegui.testing import User
from tgzr.edge.nice_apps.processes.app import app as processes_app
from tgzr.edge.nice_apps.processes.app import describe, state_of, status_icon
from tgzr.edge.nice_apps.processes.runs import Run, duration_text
from tgzr.edge.nice_client.actions import ActionCtx, ActionResult
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.plugins import ENTRY_POINT_GROUP

ORG = "https://org.test"
# The module (the package's ``app`` attribute is the NiceApp).
processes_module = importlib.import_module("tgzr.edge.nice_apps.processes.app")


def test_the_entry_point_is_declared():
    declared = [ep.value for ep in entry_points(group=ENTRY_POINT_GROUP) if ep.name == "processes"]
    assert declared == ["tgzr.edge.nice_apps.processes:ProcessesPlugin"]
    assert not processes_app.layout.left_drawer.open  # hidden by default: the list needs the width


def test_the_status_icon_and_the_duration():
    base = {"id": "r", "started_at": "2026-12-07T10:00:00+00:00"}
    assert status_icon(Run.from_json({**base, "alive": True})) == ("play_circle", "positive")
    assert status_icon(Run.from_json({**base, "exit_code": 0})) == ("check_circle", "grey")
    assert status_icon(Run.from_json({**base, "exit_code": 2})) == ("error", "negative")
    assert status_icon(Run.from_json({**base, "exit_code": -15, "terminated": True})) == ("cancel", "warning")
    edited = {**base, "alive": True, "label": {"app": "Blender", "editable": "studio-tools"}}
    assert status_icon(Run.from_json(edited)) == ("play_circle", "info")  # the shape still tells the status
    ended = Run.from_json({**base, "ended_at": "2026-12-07T10:03:12+00:00", "exit_code": 0})
    assert ended.duration() == 192 and duration_text(192) == "3 min 12 s"
    assert duration_text(45) == "45 s" and duration_text(7500) == "2 h 05 min"


def test_runs_are_described_for_people():
    native = {"label": {"app": "Blender", "version": "5.3", "files": "sh010.blend"}, "alive": True}
    assert describe(native) == "Blender 5.3: sh010.blend" and state_of(native) == "running"
    script = {"argv": ["python", "-c", "print(1)", "x"], "alive": False, "exit_code": 0}
    assert describe(script) == "python -c print(1) ..." and state_of(script) == "finished"
    assert state_of({"alive": False, "exit_code": 3}) == "exit code 3"
    assert state_of({"alive": False, "terminated": True, "exit_code": -15}) == "killed"
    assert describe({"entry": "studio.batch:build", "argv": []}) == "entry studio.batch:build"
    edited = {"id": "r", "label": {"app": "Blender", "version": "5.3", "editable": "studio-tools, acme"}}
    assert describe(edited) == "Blender 5.3"  # the editable packages are told apart
    assert Run.from_json(edited).editable == ["studio-tools", "acme"]


def test_a_result_is_json_text_or_too_large(tmp_path):
    from tgzr.edge.nice_apps.processes.runs import RunResult

    result = tmp_path / "result.json"
    run = Run.from_json({"id": "r", "entry": "e:f", "result": str(result)})
    assert run.result_value() is None  # nothing written
    result.write_text("[1, 2, 3]")
    assert run.result_value() == RunResult("json", [1, 2, 3], "[1, 2, 3]")
    assert run.result_value().summary() == "3 items"
    result.write_text('{"a": 1}')
    assert run.result_value().summary() == "1 key: a"
    result.write_text('"done"')
    assert run.result_value().summary() == '"done"'
    result.write_text("plain\nlines")
    assert run.result_value() == RunResult("text", None, "plain\nlines")
    assert run.result_value().summary() == "plain"
    assert run.result_value(limit=3).kind == "too_large"


def test_the_result_file_is_kept_with_the_run(tmp_path):
    run = Run.from_json({"id": "r", "entry": "studio.batch:build", "result": str(tmp_path / "result.json")})
    assert Run.from_json(run.to_json()) == run


class Runs:
    def __init__(self) -> None:
        self.alive = True
        self.killed: list[str] = []
        self.entry: dict[str, str] = {}  # r1's entry and result file, when a test sets them

    def install(self, agent: FakeAgent) -> None:
        def processes(_body):
            return 200, {"processes": [self.row(), self.failed()]}

        def output(_body):
            return 200, {"text": "Blender started\nhello\n", "next": 21, "size": 21, "alive": self.alive}

        def terminate(_body):
            self.killed.append("r1")
            self.alive = False
            return 200, {**self.row(), "terminated": True}

        agent.extra["/processes"] = processes
        agent.extra["/processes/r1/output"] = output
        agent.extra["/processes/r1/terminate"] = terminate

    def row(self) -> dict:
        return {
            "id": "r1",
            "org": ORG,
            "entity_id": "SH010",
            "pid": 4242,
            "argv": ["/opt/blender/blender", "--python", "startup.py"],
            "label": {"app": "Blender", "version": "5.3", "editable": "studio-tools"},
            "started_at": "2026-12-07T10:00:00+00:00",
            "alive": self.alive,
            "ended_at": None if self.alive else "2026-12-07T10:05:00+00:00",
            "exit_code": None if self.alive else -15,
            "terminated": not self.alive,
            **self.entry,
        }

    def failed(self) -> dict:
        return {
            "id": "r2",
            "org": ORG,
            "entity_id": "GONE",
            "argv": ["python", "batch.py"],
            "started_at": "2026-12-07T09:00:00+00:00",
            "ended_at": "2026-12-07T09:00:45+00:00",
            "alive": False,
            "exit_code": 1,
        }


def _contributor() -> NiceApp:
    """An app adding an action above the selected run's output."""
    contrib = NiceApp("contrib", client_api=">=3.2,<4")

    @contrib.action("copy_id", title="Copy id", contexts=["processes.process"], item=Run)
    def copy_id(ctx: ActionCtx) -> ActionResult:
        return ActionResult.notify(f"run {ctx.item.id}")

    @contrib.action("pin", title="Pin", contexts=["processes.entity"], item=EntityRef)
    def pin(ctx: ActionCtx) -> ActionResult:
        return ActionResult.notify(f"pinned {ctx.item.label}")

    return contrib


@pytest.fixture
async def runs(monkeypatch):
    shot = EntityRef("SH010", "shot", "SH010", "PX / SH010")
    monkeypatch.setattr(processes_module, "entity_of", lambda eid: shot if eid == "SH010" else None)
    monkeypatch.setattr(processes_module, "type_icons", lambda: {"shot": "movie"})
    agent = FakeAgent()
    state = Runs()
    state.install(agent)
    rt = client_runtime(ORG, "tok", agent=agent, plugins=[processes_app, _contributor()])
    manager = rt.require_apps()
    await manager.startup()

    @ui.page("/")
    @ui.page("/{_:path}")
    async def root() -> None:
        async def enter(_app) -> bool:
            return True

        ui.sub_pages(manager.routes(enter))

    yield state, agent


def _tooltip(user: User, marker: str) -> str:
    [icon] = user.find(marker=marker).elements
    return next(e.text for e in icon.descendants() if isinstance(e, ui.tooltip))


async def test_the_list_tells_each_run_s_status_in_its_icon(user: User, runs):
    _state, agent = runs
    await user.open("/apps/processes")
    await user.should_see(marker="proc-splitter")
    [splitter] = user.find(marker="proc-splitter").elements
    [page] = [e for e in splitter.ancestors() if "proc-page" in e.classes]
    assert {"flex-1", "min-h-0"} <= set(page.classes)  # fills the window: the page never scrolls
    await user.should_see("Blender 5.3 in PX / SH010", marker="proc-what-r1")
    [label] = user.find(marker="proc-what-r1").elements
    assert label.text == "Blender 5.3 in PX / SH010"  # the editable packages: in the tooltip
    await user.should_see("python batch.py in GONE", marker="proc-what-r2")  # not readable: the id
    await user.should_see("running", marker="proc-state-r1")
    await user.should_see("exit code 1", marker="proc-state-r2")
    assert any(path == "/processes" for _m, path, _b in agent.calls)
    [r1] = user.find(marker="proc-icon-r1").elements
    [r2] = user.find(marker="proc-icon-r2").elements
    assert (r1.name, r1.props["color"]) == ("play_circle", "info")  # running, with editable packages
    assert (r2.name, r2.props["color"]) == ("error", "negative")
    tip = _tooltip(user, "proc-icon-r1")
    assert tip.startswith("Started ") and "Running for" in tip
    assert tip.endswith("Editable packages: studio-tools (this computer only)")
    assert _tooltip(user, "proc-icon-r2").endswith("Ran for 45 s")
    await user.should_see(marker="proc-select")  # nothing selected yet


async def test_the_selected_run_its_actions_its_output_and_stop(user: User, runs):
    state, _agent = runs
    await user.open("/apps/processes")
    await user.should_see(marker="proc-r1")
    user.find(marker="proc-r1").click()
    # should_see matches the text OR the marker: wait on the marker alone, then compare.
    await user.should_see(marker="proc-entity")
    [title] = user.find(marker="proc-title").elements
    assert title.text == "Blender 5.3 in"
    # The entity: a dropdown with its type's icon and path, the processes.entity actions inside.
    [entity] = user.find(marker="proc-entity").elements
    assert entity.text == "PX / SH010"
    assert entity.props["icon"] == "movie" and entity.props.get("color") != "warning"
    await user.should_see(marker="action-menu-contrib.pin")
    await user.should_see("studio-tools (this computer only)", marker="proc-fact-editable")
    [editable] = user.find(marker="proc-fact-editable").elements
    assert "text-info" in editable.classes
    await user.should_see("/opt/blender/blender --python startup.py", marker="proc-fact-command")
    await user.should_see("4242 (run r1)", marker="proc-fact-process")
    await user.should_see(marker="action-contrib.copy_id")  # the processes.process actions
    await user.should_see(marker="proc-output")
    await user.should_see("Blender started", retries=60)
    user.find(marker="proc-stop-r1").click()
    await user.should_see(marker="proc-confirm")
    user.find(marker="proc-confirm-stop").click()
    await user.should_see("Blender 5.3 stopped", retries=60)
    assert state.killed == ["r1"]
    await user.should_see("killed", marker="proc-state-r1", retries=60)
    await user.should_not_see(marker="proc-stop-r1")


async def test_an_entity_that_cannot_be_read(user: User, runs):
    await user.open("/apps/processes")
    await user.should_see(marker="proc-r2")
    user.find(marker="proc-r2").click()
    await user.should_see(marker="proc-entity-gone")
    [title] = user.find(marker="proc-title").elements
    assert title.text == "python batch.py in"
    [entity] = user.find(marker="proc-entity").elements
    assert entity.text == "GONE" and entity.props["color"] == "warning"
    await user.should_see("GONE cannot be found: it was removed, or you may not read it", marker="proc-entity-gone")


async def test_current_only_shows_the_current_entity_s_runs(user: User, runs):
    await user.open("/apps/processes")
    await user.should_see(marker="proc-r2")
    user.find(marker="proc-current-only").click()  # no context yet
    await user.should_see("No current entity.", marker="proc-none")
    await user.should_not_see(marker="proc-r1")
    processes_app.context.set_entity(EntityRef("SH010", "shot", "SH010", "PX / SH010"))
    await user.should_see(marker="proc-r1", retries=60)  # follows the context
    await user.should_not_see(marker="proc-r2")
    user.find(marker="proc-current-only").click()  # off: every run again
    await user.should_see(marker="proc-r2")


async def test_the_output_lines_wrap_as_the_preferences_say(user: User, runs):
    await user.open("/apps/processes/preferences")
    await user.should_see(marker="proc-wrap")
    user.find(marker="proc-wrap").click()
    assert processes_module.current_prefs().wrap_lines  # saved: kept for the user
    await user.open("/apps/processes")
    await user.should_see(marker="proc-r1")
    user.find(marker="proc-r1").click()
    await user.should_see(marker="proc-output")
    [output] = user.find(marker="proc-output").elements
    assert "proc-wrap" in output.classes
    processes_module.prefs.delete()  # the default: not wrapped
    user.find(marker="proc-r2").click()
    await user.should_see(marker="proc-entity-gone")
    [output] = user.find(marker="proc-output").elements
    assert "proc-wrap" not in output.classes


async def test_an_entry_run_shows_its_entry_and_result(user: User, runs, tmp_path):
    state, _agent = runs
    result = tmp_path / "result.json"
    state.entry = {"entry": "studio.batch:build", "result": str(result)}
    await user.open("/apps/processes")
    await user.should_see(marker="proc-r1")
    user.find(marker="proc-r1").click()
    await user.should_see(marker="proc-fact-result")
    [entry] = user.find(marker="proc-fact-entry").elements
    [written] = user.find(marker="proc-fact-result").elements
    assert entry.text == "studio.batch:build" and written.text == "none written"
    result.write_text('{"frames": 24, "shots": ["SH010", "SH020"]}')
    user.find(marker="proc-r2").click()
    user.find(marker="proc-r1").click()
    await user.should_see("2 keys: frames, shots", retries=60)  # collapsed: what it holds
    [written] = user.find(marker="proc-fact-result").elements
    assert written.value is False  # closed by default
    [editor] = user.find(marker="proc-result-json").elements  # read only, the parsed value
    assert editor.props["properties"]["readOnly"] is True
    assert editor.props["properties"]["content"]["json"] == {"frames": 24, "shots": ["SH010", "SH020"]}
    written.set_value(True)  # opened: stays open for the next run shown
    result.write_text("not json\nat all")
    user.find(marker="proc-r2").click()
    user.find(marker="proc-r1").click()
    await user.should_see("not json", marker="proc-fact-result", retries=60)
    [written] = user.find(marker="proc-fact-result").elements
    assert written.value is True
    [text] = user.find(marker="proc-result-text").elements
    assert text.text == "not json\nat all" and "font-mono" in text.classes

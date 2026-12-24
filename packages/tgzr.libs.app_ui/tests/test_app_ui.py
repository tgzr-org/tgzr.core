"""AppUI (V3-D70): forms, the headless UI, the script package."""

from __future__ import annotations

import enum
import json
from pathlib import Path
from typing import Literal

import pytest
from pydantic import BaseModel, Field
from tgzr.libs.app_ui import (
    HEADLESS_UI,
    NOTIFY_MARKER,
    PROGRESS_MARKER,
    AppUI,
    HeadlessUI,
    InputRequired,
    UnsupportedField,
    form_fields,
)


class Quality(enum.Enum):
    DRAFT = "draft"
    FINAL = "final"


class RenderForm(BaseModel):
    frames: int = Field(ge=1, le=500, title="Frame count", description="How many frames")
    scale: float = Field(default=1.0, gt=0, le=2)
    camera: str = "CAM"
    output: Path = Path("/tmp/out")
    preview: bool = False
    pass_name: Literal["beauty", "depth"] = "beauty"
    quality: Quality = Quality.DRAFT


def test_form_fields_map_the_supported_subset_with_pydantic_ui_conventions():
    fields = {f.name: f for f in form_fields(RenderForm)}
    assert [f.kind for f in fields.values()] == ["int", "float", "str", "path", "bool", "choice", "choice"]
    frames = fields["frames"]
    assert (frames.label, frames.hint, frames.minimum, frames.maximum, frames.required) == (
        "Frame count",
        "How many frames",
        1,
        500,
        True,
    )
    assert fields["scale"].label == "Scale" and fields["scale"].maximum == 2
    assert fields["pass_name"].choices == (("beauty", "Beauty"), ("depth", "Depth"))
    assert (
        fields["quality"].choices == (("draft", "Draft"), ("final", "Final")) and fields["quality"].default == "draft"
    )
    assert fields["output"].default == "/tmp/out"


def test_another_field_type_is_refused_with_a_clear_error():
    class Bad(BaseModel):
        shots: list[str] = []

    with pytest.raises(UnsupportedField, match=r"Bad\.shots: .* is not supported in an AppUI form"):
        form_fields(Bad)


def test_headless_ask_answers_at_once_or_names_the_missing_fields():
    ui = HeadlessUI(None)
    got: list[RenderForm | None] = []
    ui.ask(RenderForm, title="Render", values={"frames": 10}, on_done=got.append)
    assert got[0] is not None and got[0].frames == 10 and got[0].quality is Quality.DRAFT
    with pytest.raises(InputRequired, match="Render: input required for frames") as e:
        ui.ask(RenderForm, title="Render", on_done=got.append)
    assert e.value.missing == ["frames"] and len(got) == 1
    form = RenderForm(frames=3)
    ui.ask(RenderForm, title="Render", values=form, on_done=got.append)
    assert got[-1] is form


def test_headless_notify_and_progress_print_one_json_line_each(capsys):
    ui = HeadlessUI(None)
    ui.notify("cache built", "warning")
    with ui.progress("Building", 2) as p:
        p.update(1, "one")
    out = capsys.readouterr()
    lines = [json.loads(line.split(":", 1)[1]) for line in out.out.splitlines()]
    assert out.out.splitlines()[0].startswith(NOTIFY_MARKER) and lines[0] == {
        "level": "warning",
        "message": "cache built",
    }
    assert all(line.startswith(PROGRESS_MARKER) for line in out.out.splitlines()[1:])
    assert [line["message"] for line in lines[1:]] == ["started", "one", "ended"]
    assert "TGZR warning: cache built" in out.err


def test_the_headless_ui_package_is_for_scripts_only():
    assert HEADLESS_UI.applies_to("script") and not HEADLESS_UI.applies_to("client")
    assert not HEADLESS_UI.applies_to("client")
    assert not HEADLESS_UI.applies_to("app")  # inside a native app, the app's own UI
    [p] = HEADLESS_UI.provisions()
    assert p.contract is AppUI and p.implementation is HeadlessUI


def test_a_script_with_services_gets_the_headless_ui(monkeypatch):
    from tgzr.orgs.connect.script import ScriptContext

    ctx = ScriptContext(services=True)
    assert isinstance(ctx.service(AppUI), HeadlessUI)  # from tgzr.libs.app_ui's tgzr.edge.services entry point

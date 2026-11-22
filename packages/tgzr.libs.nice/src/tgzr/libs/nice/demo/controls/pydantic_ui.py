"""Demos of tgzr.libs.nice.controls.pydantic_ui: one per view, on the same models."""

from __future__ import annotations

import enum
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any, Literal

from nicegui import ui
from pydantic import BaseModel, Field
from tgzr.libs.nice.controls.pydantic_ui import (
    UI,
    ChoiceField,
    FieldFactory,
    FieldOptions,
    FieldSpec,
    FieldUI,
    ModelField,
    PydanticCard,
    PydanticDialog,
    PydanticForm,
    PydanticTable,
    SliderField,
    TextField,
)

# -- a custom FieldUI ------------------------------------------------------------------------


class ColorField(FieldUI):
    """A color: a color picker in forms, a swatch in cards. Used for any str field named *color."""

    @dataclass(frozen=True)
    class Options(FieldOptions):
        swatch_size: str = "1rem"

    @classmethod
    def matches(cls, spec: FieldSpec) -> bool:
        return spec.annotation is str and spec.name.endswith("color")

    def build_input(self, value: Any) -> None:
        self.apply_ui(
            ui.color_input(self.spec.label, value=value or "#000000", on_change=self.changed).classes("w-full")
        )

    def build_display(self, value: Any) -> None:
        with ui.row().classes("items-center gap-2") as row:
            size = self.options.swatch_size
            ui.element().style(f"width: {size}; height: {size}; border-radius: 3px; background: {value}")
            ui.label(value or "")
        self.apply_ui(row, describe=False)


FACTORY = FieldFactory.default().copy()
FACTORY.register(ColorField)  # tried first: str fields named *color use it

# -- the models ------------------------------------------------------------------------------


class Kind(enum.Enum):
    CHARACTER = "char"
    PROP = "prop"
    SET = "set"


class Asset(BaseModel):
    name: str = Field(description="the asset name in the library")
    kind: Kind = Kind.CHARACTER
    color: str = Field("#3366cc", pattern=r"^#[0-9a-fA-F]{6}$")


class Task(BaseModel):
    name: str
    status: Annotated[Literal["todo", "wip", "done"], ChoiceField.Options(style="toggle")] = "todo"
    assignee: str | None = None
    done: bool = False


class Review(BaseModel):
    by: str
    approved: bool = False
    comment: Annotated[str, TextField.Options(rows=2)] = ""


class Shot(BaseModel):
    code: Annotated[str, UI(label="Shot code"), Field(examples=["sq010_sh0010", "sq010_sh0020"])]
    frames: Annotated[int, SliderField.Options(step=1), Field(ge=1, le=500, description="cut length")] = 100
    fps: float = Field(24.0, gt=0, le=120)
    due: date | None = None
    tags: list[str] = []
    asset: Annotated[Asset, ModelField.Options(summary="{name} ({kind.value})")]
    review: Review | None = None
    tasks: list[Task] = []
    notes: Annotated[str, TextField.Options(rows=3), UI(order=10, hidden=("table",))] = ""
    extra: Annotated[dict[str, Any], UI(order=11, hidden=("table",))] = {}


SHOTS = [
    Shot(
        code="sq010_sh0010",
        frames=96,
        due=date(2026, 12, 1),
        tags=["hero", "night"],
        asset=Asset(name="Ada", color="#cc3366"),
        review=Review(by="Lou", approved=True, comment="Nice timing."),
        tasks=[Task(name="layout", status="done", done=True), Task(name="animation", status="wip", assignee="Max")],
    ),
    Shot(code="sq010_sh0020", frames=48, asset=Asset(name="Lamp", kind=Kind.PROP), tasks=[Task(name="layout")]),
    Shot(
        code="sq020_sh0010",
        frames=210,
        fps=25,
        tags=["fx"],
        asset=Asset(name="Forest", kind=Kind.SET),
        extra={"camera": "A", "lens": 35},
    ),
]

# -- the demos -------------------------------------------------------------------------------


def demo_PydanticCard() -> None:  # noqa: N802
    PydanticCard(SHOTS[0], factory=FACTORY, title=SHOTS[0].code).classes("w-full")


def demo_PydanticForm() -> None:  # noqa: N802
    with ui.row().classes("w-full items-start no-wrap"):
        with ui.column().classes("col"):
            ui.label("Edit (the original is never changed)").classes("text-subtitle1")
            form = PydanticForm(SHOTS[0], factory=FACTORY, on_submit=lambda shot: show(shot))
        with ui.column().classes("col"):
            ui.label("Last submitted model").classes("text-subtitle1")
            card = PydanticCard(SHOTS[0], factory=FACTORY).classes("w-full")
            code = ui.code(SHOTS[0].model_dump_json(indent=2), language="json").classes("w-full")
            ui.button("Reset the form", on_click=form.reset).props("flat")

    def show(shot: Shot) -> None:
        card.value = shot
        code.content = shot.model_dump_json(indent=2)
        ui.notify(f"{shot.code} is valid", type="positive")


def demo_PydanticTable() -> None:  # noqa: N802
    selected = ui.label("Click a row for details; select rows with the checkboxes.").classes("text-caption")

    async def details(shot: Shot) -> None:
        dialog = PydanticDialog(shot, factory=FACTORY, mode="card", title=shot.code)
        await dialog
        dialog.delete()

    PydanticTable(
        SHOTS,
        factory=FACTORY,
        selection="multiple",
        on_row_click=details,
        on_select=lambda shots: selected.set_text(f"Selected: {', '.join(s.code for s in shots) or '-'}"),
    )


def demo_PydanticDialog() -> None:  # noqa: N802
    async def new_task() -> None:
        dialog = PydanticDialog(Task, factory=FACTORY, title="New task")
        task = await dialog
        dialog.delete()
        ui.notify(f"Created {task!r}" if task else "Cancelled")

    async def edit_shot() -> None:
        dialog = PydanticDialog(SHOTS[1], factory=FACTORY, title=f"Edit {SHOTS[1].code}")
        shot = await dialog
        dialog.delete()
        ui.notify(f"Edited: {shot.model_dump_json()}" if shot else "Cancelled", multi_line=True)

    with ui.row():
        ui.button("New task…", icon="add", on_click=new_task)
        ui.button("Edit a shot…", icon="edit", on_click=edit_shot)

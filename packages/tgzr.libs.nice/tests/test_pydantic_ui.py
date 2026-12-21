import asyncio
import enum
from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated, Literal, Optional

import pytest
from nicegui import ui
from nicegui.testing.user_interaction import UserInteraction
from pydantic import BaseModel, Field
from tgzr.libs.nice.controls.pydantic_ui import (
    UI,
    BoolField,
    ChoiceField,
    ColorField,
    DateField,
    FieldFactory,
    FieldOptions,
    FieldUI,
    JsonField,
    ListField,
    ModelField,
    ModelListField,
    NumberField,
    PydanticCard,
    PydanticDialog,
    PydanticForm,
    PydanticTable,
    SliderField,
    StrField,
    TextField,
)
from tgzr.libs.nice.demo.app import root as demo_root
from tgzr.libs.nice.demo.controls import pydantic_ui as demo


class Kind(enum.Enum):
    CHARACTER = "char"
    PROP = "prop"


class Asset(BaseModel):
    name: str = ""
    kind: Kind = Kind.CHARACTER


class Task(BaseModel):
    name: str
    status: Literal["todo", "wip", "done"] = "todo"
    done: bool = False


class Shot(BaseModel):
    code: Annotated[str, UI(label="Shot code", hint="like sq010_sh0010")]
    frames: Annotated[int, SliderField.Options(step=10), Field(ge=1, le=500)] = 100
    fps: float = Field(24.0, gt=0, description="frames per second")
    notes: Annotated[str, TextField.Options(rows=2)] | None = None
    due: date | None = None
    tags: list[str] = []
    asset: Asset
    review: Asset | None = None
    tasks: list[Task] = []
    extra: dict = {}
    secret: Annotated[str, UI(hidden=("card", "table"), order=99)] = ""


SHOT = Shot(
    code="sq010_sh0010",
    frames=120,
    tags=["hero"],
    asset=Asset(name="Ada"),
    tasks=[Task(name="layout"), Task(name="anim", status="wip")],
)


def click_in(user, container, text: str) -> None:
    """Click the button labelled ``text`` inside ``container`` (other dialogs or forms may have one too)."""
    buttons = {el for el in container.descendants() if isinstance(el, ui.button) and el.props.get("label") == text}
    assert buttons, f"no {text!r} button"
    UserInteraction(user, buttons, None).click()


async def eventually(condition, timeout: float = 2.0) -> None:
    for _ in range(int(timeout / 0.01)):
        if condition():
            return
        await asyncio.sleep(0.01)
    assert condition()


# -- resolution ------------------------------------------------------------------------------


def test_builtin_resolution_and_specs():
    factory = FieldFactory.default()
    resolved = {s.name: factory.resolve(s) for s in factory.specs(Shot)}
    assert resolved == {
        "code": StrField,
        "frames": SliderField,
        "fps": NumberField,
        "notes": TextField,
        "due": DateField,
        "tags": ListField,
        "asset": ModelField,
        "review": ModelField,
        "tasks": ModelListField,
        "extra": JsonField,
        "secret": StrField,
    }
    specs = {s.name: s for s in factory.specs(Shot)}
    assert specs["code"].label == "Shot code" and specs["code"].hint == "like sq010_sh0010"
    assert specs["code"].required and not specs["frames"].required
    assert specs["fps"].hint == "frames per second" and specs["fps"].constraints == {"gt": 0}
    assert specs["frames"].constraints == {"ge": 1, "le": 500}
    assert specs["notes"].nullable and specs["notes"].annotation is str  # Optional[Annotated[...]] unwrapped
    assert specs["notes"].options == TextField.Options(rows=2)
    assert specs["review"].nullable and specs["review"].annotation is Asset
    assert specs["due"].label == "Due"


def test_a_color_format_in_the_schema_selects_the_color_field():
    class Look(BaseModel):
        color: str = Field(default="", json_schema_extra={"format": "color"})
        other: str = Field(default="", json_schema_extra={"format": "email"})
        plain: str = ""

    factory = FieldFactory.default()
    resolved = {s.name: factory.resolve(s) for s in factory.specs(Look)}
    assert resolved == {"color": ColorField, "other": StrField, "plain": StrField}


def test_hidden_and_order():
    factory = FieldFactory.default()
    assert [s.name for s in factory.specs(Shot, "form")][-1] == "secret"
    assert "secret" not in [s.name for s in factory.specs(Shot, "card")]
    assert [s.name for s in factory.specs(Shot, "form", fields=["fps", "code"])] == ["fps", "code"]
    assert "code" not in [s.name for s in factory.specs(Shot, "form", exclude=["code"])]
    with pytest.raises(ValueError):
        factory.specs(Shot, fields=["nope"])


def test_ui_options_merge():
    class M(BaseModel):
        a: Annotated[str, UI(label="A", readonly=True), UI(hint="h")] = ""

    spec = FieldFactory.default().specs(M)[0]
    assert (spec.label, spec.hint, spec.ui.readonly) == ("A", "h", True)


def test_two_field_options_are_an_error():
    class M(BaseModel):
        a: Annotated[str, TextField.Options(), StrField.Options()] = ""

    with pytest.raises(TypeError):
        FieldFactory.default().specs(M)


def test_registration_order_and_options_select_unregistered():
    class Upper(FieldUI):
        @classmethod
        def matches(cls, spec):
            return spec.annotation is str

    class Color(FieldUI):
        @dataclass(frozen=True)
        class Options(FieldOptions):
            alpha: bool = False

    class M(BaseModel):
        a: str = ""
        c: Annotated[str, Color.Options(alpha=True)] = ""

    default = FieldFactory.default()
    custom = default.copy()
    assert custom.register(Upper) is Upper
    a, c = custom.specs(M)
    assert custom.resolve(a) is Upper and default.resolve(a) is StrField  # the default one is unchanged
    assert custom.resolve(c) is Color and default.resolve(c) is Color  # Options select it, registered or not

    @custom.register
    class Later(Upper):
        pass

    assert custom.resolve(a) is Later  # the last registered is tried first
    with pytest.raises(TypeError):
        custom.register(int)  # type: ignore[arg-type]


# -- form ------------------------------------------------------------------------------------


async def test_form_from_class_and_submit(simulate):
    made, submitted = {}, []

    def root():
        made["form"] = PydanticForm(Shot, on_submit=submitted.append)

    async with simulate(root) as user:
        await user.open("/")
        form: PydanticForm[Shot] = made["form"]
        uis = form.field_uis
        assert "secret" in uis and isinstance(uis["frames"], SliderField)
        assert uis["frames"].get_value() == 100

        await form.submit()  # code and asset.name… code is required
        assert submitted == []
        assert uis["code"].element.props["error"] is True
        assert "Field required" in uis["code"].element.props["error-message"]

        uis["code"].set_value("sq020_sh0030")
        uis["tags"].set_value(["a", "b"])
        await form.submit()
        assert len(submitted) == 1
        shot = submitted[0]
        assert isinstance(shot, Shot) and shot.code == "sq020_sh0030" and shot.tags == ["a", "b"]
        assert shot.asset == Asset() and shot.review is None and form.value is shot
        assert uis["code"].element.props["error"] is False


async def test_form_from_instance_keeps_the_original(simulate):
    made = {}

    def root():
        made["form"] = PydanticForm(SHOT, fields=["code", "asset", "tasks"])

    async with simulate(root) as user:
        await user.open("/")
        form = made["form"]
        form.field_uis["code"].set_value("changed")
        nested = form.field_uis["asset"].form
        nested.field_uis["name"].set_value("Bob")
        nested.field_uis["kind"].set_value(Kind.PROP)
        shot = form.validate()
        assert shot is not None and shot is not SHOT
        assert (shot.code, shot.asset.name, shot.asset.kind) == ("changed", "Bob", Kind.PROP)
        assert shot.frames == SHOT.frames and shot.tasks == SHOT.tasks  # fields not shown keep their value
        assert SHOT.code == "sq010_sh0010" and SHOT.asset.name == "Ada"
        form.reset()
        assert form.field_uis["code"].get_value() == "sq010_sh0010"


async def test_nested_errors_reach_the_nested_field(simulate):
    class Inner(BaseModel):
        count: int = Field(0, ge=0)

    class Outer(BaseModel):
        inner: Inner = Inner()

    made = {}

    def root():
        made["form"] = PydanticForm(Outer)

    async with simulate(root) as user:
        await user.open("/")
        form = made["form"]
        count = form.field_uis["inner"].form.field_uis["count"]
        count.set_value(-3)
        assert form.validate() is None
        assert count.element.props["error"] is True
        assert "greater than or equal to 0" in count.element.props["error-message"]


async def test_optional_model_create_and_remove(simulate):
    made = {}

    def root():
        made["form"] = PydanticForm(SHOT, fields=["review"])

    async with simulate(root) as user:
        await user.open("/")
        form = made["form"]
        review: ModelField = form.field_uis["review"]
        assert review.form is None and form.validate().review is None
        user.find("Create").click()
        await eventually(lambda: review.form is not None)
        review.form.field_uis["name"].set_value("Rev")
        assert form.validate().review == Asset(name="Rev")
        user.find("Remove").click()
        await eventually(lambda: review.form is None)
        assert form.validate().review is None


async def test_model_list_add_edit_delete_through_dialogs(simulate):
    made = {}

    def root():
        made["form"] = PydanticForm(SHOT, fields=["tasks"])

    async with simulate(root) as user:
        await user.open("/")
        form = made["form"]
        tasks: ModelListField = form.field_uis["tasks"]
        assert [m.name for m in tasks.table.models] == ["layout", "anim"]

        click_in(user, form, "Add")
        dialog = await _open_dialog(user)
        dialog.form.field_uis["name"].set_value("light")
        dialog.form.field_uis["status"].set_value("done")
        click_in(user, dialog, "Save")
        await eventually(lambda: len(tasks.table.models) == 3)
        assert form.validate().tasks[-1] == Task(name="light", status="done")

        tasks.table.selected = [tasks.table.rows[0]]
        tasks._update_buttons()
        click_in(user, form, "Delete")
        await eventually(lambda: len(tasks.table.models) == 2)
        assert [t.name for t in form.validate().tasks] == ["anim", "light"]
        assert [t.name for t in SHOT.tasks] == ["layout", "anim"]  # the original is untouched


async def _open_dialog(user) -> PydanticDialog:
    found = []

    def opened():
        found[:] = [el for el in user.client.elements.values() if isinstance(el, PydanticDialog) and el.value]
        return bool(found)

    await eventually(opened)
    return found[0]


# -- card, table, dialog ---------------------------------------------------------------------


async def test_card_shows_values_nested_and_hides(simulate):
    def root():
        PydanticCard(SHOT, title="A shot")

    async with simulate(root) as user:
        await user.open("/")
        await user.should_see("A shot")
        await user.should_see("Shot code")
        await user.should_see("sq010_sh0010")
        await user.should_see("Ada")  # nested card
        await user.should_see("Character")  # enum label
        assert len(user.find(kind=PydanticTable).elements) == 1  # the tasks
        await user.should_not_see("Secret")


async def test_table_columns_cells_and_models(simulate):
    made, clicked = {}, []

    def root():
        made["table"] = PydanticTable(
            [SHOT, SHOT.model_copy(update={"code": "b", "tasks": []})], on_row_click=clicked.append
        )

    async with simulate(root) as user:
        await user.open("/")
        table: PydanticTable[Shot] = made["table"]
        names = [c["name"] for c in table.columns]
        assert "secret" not in names and names[0] == "code"
        row = table.rows[0]
        assert row["asset"] == "Ada" and row["tasks"] == "2 items" and row["tags"] == "hero"
        assert row["frames"] == "120" and table.rows[1]["tasks"] == "0 items"
        table.models = [SHOT]
        assert len(table.rows) == 1
        user.find(kind=PydanticTable).trigger("rowClick", [{}, table.rows[0], 0])
        assert clicked == [SHOT]
        with pytest.raises(TypeError):
            PydanticTable([])


async def test_dialog_result(simulate):
    results = []

    async def ask():
        dialog = PydanticDialog(Task)
        results.append(await dialog)
        dialog.delete()

    def root():
        ui.button("Ask", on_click=ask)

    async with simulate(root) as user:
        await user.open("/")
        user.find("Ask").click()
        dialog = await _open_dialog(user)
        click_in(user, dialog, "Save")  # name is required
        await asyncio.sleep(0.05)
        assert results == [] and dialog.value
        assert "Field required" in dialog.form.field_uis["name"].element.props["error-message"]
        dialog.form.field_uis["name"].set_value("x")
        click_in(user, dialog, "Save")
        await eventually(lambda: results == [Task(name="x")])

        user.find("Ask").click()
        dialog = await _open_dialog(user)
        click_in(user, dialog, "Cancel")
        await eventually(lambda: results[-1:] == [None])


async def test_self_referencing_model_is_bounded(simulate):
    class Node(BaseModel):
        name: str = "n"
        child: "Node" = None  # type: ignore[assignment]

    Node.model_rebuild()

    class Chain(BaseModel):
        name: str = "n"
        next: Optional["Chain"] = None

    Chain.model_rebuild()
    deep = Chain()
    for i in range(10):
        deep = Chain(name=f"c{i}", next=deep)

    def root():
        PydanticCard(deep)
        PydanticForm(deep)

    async with simulate(root) as user:
        await user.open("/")
        await user.should_see("c9")
        assert len(user.find(kind=PydanticCard).elements) <= 7  # 1 + MAX_DEPTH nested cards


async def test_value_round_trip_of_builtin_fields(simulate):
    class All(BaseModel):
        when: date = date(2026, 11, 5)
        at: datetime | None = None
        kinds: list[Kind] = [Kind.PROP]
        level: Annotated[Literal[1, 2, 3], ChoiceField.Options(style="toggle")] = 2
        ok: Annotated[bool, BoolField.Options(checkbox=True)] = True
        count: int = 3
        data: dict = {"a": [1, 2]}
        password: Annotated[str, StrField.Options(password=True)] = "s3cret"

    made = {}

    def root():
        made["form"] = PydanticForm(All())
        made["card"] = PydanticCard(All())

    async with simulate(root) as user:
        await user.open("/")
        form = made["form"]
        assert form.validate() == All()  # unchanged values survive the UI round trip
        uis = form.field_uis
        uis["when"].set_value(date(2027, 1, 2))
        uis["at"].set_value(datetime(2026, 1, 1, 12, 30))
        uis["kinds"].set_value([Kind.CHARACTER, Kind.PROP])
        uis["level"].set_value(3)
        uis["data"].element.value = '{"b": true}'
        result = form.validate()
        assert result == All(
            when=date(2027, 1, 2),
            at=datetime(2026, 1, 1, 12, 30),
            kinds=[Kind.CHARACTER, Kind.PROP],
            level=3,
            data={"b": True},
        )
        uis["data"].element.value = "{not json"
        assert form.validate() is None and uis["data"].element.props["error"] is True
        texts = [el.text for el in made["card"].descendants() if isinstance(el, ui.label)]
        assert "••••••" in texts and "s3cret" not in texts  # the card hides the password


# -- demo ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name, expected",
    [
        ("PydanticCard", "Nice timing."),
        ("PydanticForm", "Last submitted model"),
        ("PydanticTable", "Click a row for details"),  # table cells are props, not seen by should_see
        ("PydanticDialog", "New task…"),
    ],
)
async def test_demo_pages(simulate, name, expected):
    async with simulate(demo_root) as user:
        await user.open(f"/controls.pydantic_ui/{name}")
        await user.should_see(f"from tgzr.libs.nice.controls.pydantic_ui import {name}")
        await user.should_see(expected)


async def test_demo_form_round_trip_and_custom_field(simulate):
    async with simulate(demo_root) as user:
        await user.open("/controls.pydantic_ui/PydanticForm")
        await user.should_see("Last submitted model")
        form = next(el for el in user.client.elements.values() if isinstance(el, PydanticForm))
        assert isinstance(form.field_uis["asset"].form.field_uis["color"], demo.ColorField)
        form.field_uis["code"].set_value("sq030_sh0010")
        click_in(user, form, "Save")
        await user.should_see("sq030_sh0010 is valid")
        assert demo.SHOTS[0].code == "sq010_sh0010"

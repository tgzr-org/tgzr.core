"""Settings inherited down the entity tree (V3-D49, settings.md)."""

from __future__ import annotations

from typing import Literal

import pytest
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.tasks.server
from org_conftest import ISSUER, member_token
from pydantic import BaseModel, Field
from tgzr.orgs.contract import SettingsKeyRef
from tgzr.orgs.contract.cascading import CascadingMap, EnvVarOps, RequirementOps
from tgzr.orgs.org.auth import Forbidden, system_principal
from tgzr.orgs.org.modules import CommandRejected, Module, ModuleDefinitionError
from tgzr.orgs.org.modules.api import SettingsKey

A = system_principal("test")


class ShotSettings(BaseModel):
    fps: float = 24.0
    resolution: tuple[int, int] = (1920, 1080)
    color_space: Literal["ACEScg", "sRGB"] = "ACEScg"
    storage_roots: dict[str, str] = {}


shot_key = SettingsKeyRef[ShotSettings]("acme.shot")


class TrackerSettings(BaseModel):
    url: str = ""


tracker_key = SettingsKeyRef[TrackerSettings]("acme.tracker")


class ToolSettings(BaseModel):
    version: str | None = None
    requirements: RequirementOps = Field(default_factory=RequirementOps)


class ToolsSettings(BaseModel):
    """Cascading types (V3-D61): their values add up down the tree."""

    env: EnvVarOps = Field(default_factory=EnvVarOps)
    tools: CascadingMap[ToolSettings] = Field(default_factory=CascadingMap[ToolSettings])


tools_key = SettingsKeyRef[ToolsSettings]("acme.tools")


class LayoutSettings(BaseModel):
    scheme: str = "plain"
    options: dict[str, str] = {}


layout_key = SettingsKeyRef[LayoutSettings]("acme.layout")
checked: list[tuple[str, dict]] = []


def check_layout(ctx, values) -> None:
    """Options go with the scheme set at the same level; "nope" is not installed."""
    checked.append((ctx.namespace, dict(values)))
    if "options" in values and "scheme" not in values:
        raise CommandRejected("set the scheme with its options")
    if values.get("scheme") == "nope":
        raise CommandRejected("no scheme 'nope' is installed")


acme = Module(
    namespace="acme",
    version="1.0.0",
    publisher="platform",
    permissions={"acme:configure": {"org": "admin"}},
    settings=[
        SettingsKey(shot_key, title="Shot"),
        SettingsKey(tracker_key, title="Tracker", write="acme:configure"),
        SettingsKey(tools_key, title="Tools"),
        SettingsKey(layout_key, title="Layout", levels="top_level", check=check_layout),
        SettingsKey(SettingsKeyRef[LayoutSettings]("acme.bank"), title="Bank", levels="org"),
    ],
)


@pytest.fixture
def first_party_modules():
    return [tgzr.orgs.modules.directory.server.module, tgzr.orgs.modules.tasks.server.module, acme]


class Tree:
    """PX > EP01 > SH010, EP03 > SH030. ben manages EP03, cy views PX."""

    def __init__(self, org, issuer) -> None:
        self.org = org
        org.seed_access()
        org.seed_entity_types()
        for t in ("episode", "shot"):
            parents = {"episode": ["project"], "shot": ["episode"]}[t]
            org.commands.execute(
                A, "entities.EntityType", "define", {"name": t, "title": t, "allowed_parents": parents}
            )
        org.catch_up()

        def make(t: str, code: str, parent: str | None) -> str:
            payload = {"type": t, "code": code, "parent_id": parent}
            return org.commands.execute(A, "entities.Entity", "create", payload).aggregate_id

        self.px = make("project", "PX", None)
        self.ep01, self.ep03 = make("episode", "EP01", self.px), make("episode", "EP03", self.px)
        self.sh010, self.sh030 = make("shot", "SH010", self.ep01), make("shot", "SH030", self.ep03)
        self.ben = org.authenticator.authenticate(member_token(org, issuer, "ben", "member"))
        self.cy = org.authenticator.authenticate(member_token(org, issuer, "cy", "member"))
        for sub, obj, rel in (("ben", self.ep03, "manager"), ("cy", self.px, "viewer")):
            org.commands.execute(
                A,
                "access.Tuple",
                "grant",
                {"object": f"entity:{obj}", "relation": rel, "subject": f"user:{ISSUER}|{sub}"},
            )
        org.catch_up()

    def set(self, who, entity_id, values, key="acme.shot"):
        self.org.commands.execute(who, "settings.Value", "set", {"entity_id": entity_id, "key": key, "values": values})
        self.org.catch_up()

    def unset(self, who, entity_id, fields, key="acme.shot"):
        self.org.commands.execute(
            who, "settings.Value", "unset", {"entity_id": entity_id, "key": key, "fields": fields}
        )
        self.org.catch_up()

    def effective(self, who, entity_id, key="acme.shot"):
        return self.org.queries.run(who, "settings", "effective", {"entity_id": entity_id, "key": key})


@pytest.fixture
def tree(org, issuer):
    return Tree(org, issuer)


def test_the_closest_level_wins_and_unset_gives_the_inherited_value_back(tree):
    tree.set(A, None, {"fps": 24})
    tree.set(A, tree.ep03, {"fps": 25})
    e = tree.effective(A, tree.sh030)
    assert e.values["fps"] == 25 and e.sources["fps"].level == tree.ep03 and e.sources["fps"].label == "EP03"
    assert tree.effective(A, tree.sh010).values["fps"] == 24
    assert tree.effective(A, tree.sh010).sources["fps"].label == "the organization"
    assert tree.effective(A, tree.sh010).values["color_space"] == "ACEScg"  # the model's default
    tree.unset(A, tree.ep03, ["fps"])
    assert tree.effective(A, tree.sh030).values["fps"] == 24


def test_effective_many_answers_each_entity_like_effective(tree):
    tree.set(A, None, {"fps": 24})
    tree.set(A, tree.ep03, {"fps": 25})
    tree.set(A, tree.sh030, {"color_space": "sRGB"})
    ids = [tree.sh030, tree.sh010, tree.ep03, "nope", tree.sh030]
    many = tree.org.queries.run(tree.cy, "settings", "effective_many", {"entity_ids": ids, "key": "acme.shot"})
    # in the order given, once each; an unknown entity is left out
    assert [e.entity_id for e in many] == [tree.sh030, tree.sh010, tree.ep03]
    for e in many:
        assert e == tree.effective(tree.cy, e.entity_id)
    assert many[0].values["fps"] == 25 and many[0].sources["color_space"].label == "SH030"
    # ben manages EP03 only: the entities he may not read the key on are left out
    mine = tree.org.queries.run(tree.ben, "settings", "effective_many", {"entity_ids": ids, "key": "acme.shot"})
    assert [e.entity_id for e in mine] == [tree.sh030, tree.ep03]


def test_moving_an_entity_changes_its_effective_values(tree):
    tree.set(A, tree.ep03, {"fps": 25})
    assert tree.effective(A, tree.sh010).values["fps"] == 24.0
    tree.org.commands.execute(A, "entities.Entity", "move", {"parent_id": tree.ep03}, tree.sh010)
    tree.org.catch_up()
    assert tree.effective(A, tree.sh010).values["fps"] == 25


def test_a_partial_set_keeps_the_other_fields_and_dicts_are_replaced(tree):
    tree.set(A, tree.px, {"fps": 30, "storage_roots": {"linux": "/mnt", "windows": "P:"}})
    tree.set(A, tree.px, {"color_space": "sRGB"})
    tree.set(A, tree.ep01, {"storage_roots": {"linux": "/fast"}})
    e = tree.effective(A, tree.sh010)
    assert (e.values["fps"], e.values["color_space"]) == (30, "sRGB")
    assert e.values["storage_roots"] == {"linux": "/fast"}  # replaced, not merged (settings.md)


def test_cascading_fields_add_up_down_the_tree(tree):
    tree.set(A, None, {"env": [{"op": "set", "name": "STUDIO", "value": "acme"}]}, key="acme.tools")
    tree.set(
        A,
        tree.px,
        {"tools": {"blender": {"version": "5.3", "requirements": [{"op": "add", "requirement": "numpy>=1.26"}]}}},
        key="acme.tools",
    )
    tree.set(
        A,
        tree.ep01,
        {
            "env": [{"op": "prepend_path", "name": "PATH", "value": "/opt/acme"}],
            "tools": {
                "blender": {"requirements": [{"op": "add", "requirement": "acme-tools"}]},
                "krita": {"version": "5.2"},
            },
        },
        key="acme.tools",
    )
    e = tree.effective(A, tree.sh010, key="acme.tools")
    values = ToolsSettings.model_validate(e.values)
    assert [op.name for op in values.env.root] == ["STUDIO", "PATH"]
    blender = values.tools.root["blender"]
    assert blender.version == "5.3"  # not a cascading field: inherited, not reset by EP01
    assert blender.requirements.apply() == ["acme-tools", "numpy>=1.26"]
    assert values.tools.root["krita"].version == "5.2"
    assert e.sources["tools"].level == tree.ep01  # the last level adding to it
    # EP03 inherits only the org's and the project's
    other = ToolsSettings.model_validate(tree.effective(A, tree.sh030, key="acme.tools").values)
    assert other.tools.root["blender"].requirements.apply() == ["numpy>=1.26"] and len(other.env.root) == 1
    # each entry of a CascadingMap names the last level that set it (V3-D74)
    assert {k: v.label for k, v in e.entry_sources["tools"].items()} == {"blender": "EP01", "krita": "EP01"}
    assert {k: v.label for k, v in tree.effective(A, tree.sh030, key="acme.tools").entry_sources["tools"].items()} == {
        "blender": "PX"
    }
    assert "env" not in e.entry_sources  # not a map


def test_overrides_list_the_levels_setting_a_key(tree):
    """The Settings app's tree marks (V3-D74): every readable level setting fields of a key."""
    tree.set(A, None, {"fps": 24})
    tree.set(A, tree.sh010, {"fps": 25, "color_space": "sRGB"})
    tree.set(A, tree.ep03, {"fps": 30})
    tree.set(A, tree.ep01, {"url": "x"}, key="acme.tracker")  # another key
    rows = tree.org.queries.run(A, "settings", "overrides", {"key": "acme.shot"})
    assert [(r.label, r.fields) for r in rows] == [
        ("the organization", ["fps"]),
        ("EP03", ["fps"]),
        ("SH010", ["color_space", "fps"]),
    ]
    assert rows[0].level == "org:self" and rows[0].ancestors == []
    assert rows[2].level == tree.sh010 and rows[2].ancestors == [tree.px, tree.ep01]
    # unset to nothing: the level is gone
    tree.unset(A, tree.ep03, ["fps"])
    assert [r.label for r in tree.org.queries.run(A, "settings", "overrides", {"key": "acme.shot"})] == [
        "the organization",
        "SH010",
    ]
    with pytest.raises(CommandRejected, match="unknown settings key"):
        tree.org.queries.run(A, "settings", "overrides", {"key": "acme.nope"})


def test_unknown_keys_fields_and_invalid_values_are_refused(tree):
    with pytest.raises(CommandRejected, match="unknown settings key"):
        tree.set(A, None, {"fps": 1}, key="acme.nope")
    with pytest.raises(CommandRejected, match="unknown field"):
        tree.set(A, None, {"frames": 1})
    with pytest.raises(CommandRejected, match="invalid value: color_space"):
        tree.set(A, None, {"color_space": "P3"})
    with pytest.raises(CommandRejected, match="no entity"):
        tree.set(A, "nope", {"fps": 1})


def test_managers_set_their_subtree_and_viewers_read(tree):
    tree.set(tree.ben, tree.ep03, {"fps": 25})
    tree.set(tree.ben, tree.sh030, {"fps": 50})
    with pytest.raises(Forbidden):
        tree.set(tree.ben, tree.ep01, {"fps": 12})
    with pytest.raises(Forbidden):
        tree.set(tree.ben, None, {"fps": 12})
    assert tree.effective(tree.cy, tree.sh030).values["fps"] == 50
    with pytest.raises(Forbidden):
        tree.set(tree.cy, tree.sh030, {"fps": 1})


def test_a_key_with_its_own_write_permission(tree):
    with pytest.raises(Forbidden, match="acme:configure"):
        tree.set(tree.ben, tree.ep03, {"url": "https://tracker"}, key="acme.tracker")
    tree.set(A, None, {"url": "https://tracker"}, key="acme.tracker")
    assert tree.effective(tree.cy, tree.sh010, key="acme.tracker").values["url"] == "https://tracker"


def test_levels_list_each_level_with_who_changed_it(tree):
    tree.set(A, tree.ep03, {"fps": 25})
    e = tree.effective(tree.ben, tree.sh030)  # ben manages EP03
    assert e.sources["fps"].label == "EP03"
    levels = tree.org.queries.run(tree.ben, "settings", "levels", {"entity_id": tree.sh030, "key": "acme.shot"})
    # ben holds a relation on EP03 only (V3-D84): PX, above it, is named "inherited", without its id.
    assert [lv.label for lv in levels] == ["the organization", "inherited", "EP03", "SH030"]
    assert levels[2].values == {"fps": 25} and levels[2].changed_by == "org|test" and levels[2].changed_at
    assert levels[1].values == {} and levels[1].level is None


def test_keys_are_published_with_their_schema(tree):
    keys = {k.name: k for k in tree.org.queries.run(tree.cy, "settings", "keys", {})}
    assert keys["acme.shot"].schema_["properties"]["fps"]["default"] == 24.0
    assert keys["acme.tracker"].write == "acme:configure" and keys["acme.shot"].write == "settings:write"


def test_a_stored_value_that_no_longer_fits_is_skipped():
    from tgzr.orgs.contract.cascading import fold_levels

    class Old(BaseModel):
        fps: float = 24.0

    model, sources, ignored = fold_levels(Old, [("org:self", {"fps": 30, "gone": 1}), ("e1", {"fps": "fast"})])
    assert model.fps == 30 and sources == {"fps": "org:self"}
    assert ignored == [("org:self", "gone", "not in the model any more"), ("e1", "fps", "no longer a valid value")]


def test_keys_are_checked_when_the_module_is_defined():
    class Required(BaseModel):
        fps: float

    with pytest.raises(ModuleDefinitionError, match="fps has no default"):
        Module(
            namespace="bad",
            version="1.0",
            publisher="p",
            settings=[SettingsKey(SettingsKeyRef[Required]("bad.shot"), title="x")],
        )
    with pytest.raises(ModuleDefinitionError, match="must be in the module's namespace"):
        Module(namespace="bad", version="1.0", publisher="p", settings=[SettingsKey(shot_key, title="x")])


def test_a_top_level_only_key_and_its_check(tree):
    tree.set(A, None, {"scheme": "fancy"}, key="acme.layout")  # the org root
    tree.set(A, tree.px, {"scheme": "fancy", "options": {"sep": "-"}}, key="acme.layout")  # a project
    with pytest.raises(CommandRejected, match="top-level entity only"):
        tree.set(A, tree.ep03, {"scheme": "fancy"}, key="acme.layout")
    with pytest.raises(CommandRejected, match="is installed"):
        tree.set(A, tree.px, {"scheme": "nope"}, key="acme.layout")
    with pytest.raises(CommandRejected, match="with its options"):
        tree.unset(A, tree.px, ["scheme"], key="acme.layout")  # what would remain is checked
    assert checked[-1] == ("acme", {"options": {"sep": "-"}})  # the declaring module's context
    tree.unset(A, tree.px, ["scheme", "options"], key="acme.layout")  # nothing left: no check
    assert tree.effective(A, tree.sh030, key="acme.layout").values["scheme"] == "fancy"
    keys = {k.name: k for k in tree.org.queries.run(A, "settings", "keys", {})}
    assert keys["acme.layout"].levels == "top_level" and keys["acme.shot"].levels == "all"


def test_an_org_only_key(tree):
    tree.set(A, None, {"scheme": "fancy"}, key="acme.bank")
    for entity in (tree.px, tree.ep03):
        with pytest.raises(CommandRejected, match="organization"):
            tree.set(A, entity, {"scheme": "fancy"}, key="acme.bank")
    assert tree.effective(A, tree.sh030, key="acme.bank").values["scheme"] == "fancy"  # read anywhere


def test_levels_must_be_known():
    with pytest.raises(ModuleDefinitionError, match="levels must be one of"):
        Module(
            namespace="bad",
            version="1.0",
            publisher="p",
            settings=[SettingsKey(SettingsKeyRef[LayoutSettings]("bad.layout"), title="x", levels="shots")],
        )

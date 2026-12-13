"""The entity_collections module (V3-D66, entity-collections.md): collections folded down the
tree, ordered members, typed attributes, views seen from an entity, their columns."""

from __future__ import annotations

from typing import Literal

import pytest
from org_conftest import *  # noqa: F403 - the org fixtures (org, issuer...)
from org_conftest import ISSUER, member_token
from pydantic import BaseModel
from tgzr.orgs.contract import SettingsKeyRef, StoredEvent, typed
from tgzr.orgs.modules.entity_collections import contract
from tgzr.orgs.modules.entity_collections import server as ec_server
from tgzr.orgs.modules.entity_collections.contract import EntityCollectionType, EntityViewCriteria
from tgzr.orgs.modules.entity_collections.server import module as ec_module
from tgzr.orgs.org.auth import Forbidden, system_principal
from tgzr.orgs.org.modules import CommandRejected, Module
from tgzr.orgs.org.modules.api import SettingsKey

A = system_principal("test")


class Review(BaseModel):
    reviewer: str = ""
    round: int = 1


class ReviewItem(BaseModel):
    status: Literal["todo", "ok", "retake"] = "todo"
    note: str = ""


review = EntityCollectionType[Review, ReviewItem]("dailies.review", title="Review", accepts=("shot",))


class ShotSettings(BaseModel):
    fps: float = 24.0


shot_key = SettingsKeyRef[ShotSettings]("dailies.shot")

dailies = Module(
    namespace="dailies",
    version="1.0.0",
    publisher="platform",
    org_api=">=2.3,<3",
    requires=("entity_collections",),
    contributes={"entity_collections.types": [review]},
    settings=[SettingsKey(shot_key, title="Shot")],
)


@pytest.fixture
def first_party_modules():
    return [ec_module, dailies]


class Studio:
    """PX > EP01 > SH010, SH020; PX > EP02 > SH030; PX > CHAR (asset).
    ben edits EP01; cy views PX."""

    def __init__(self, org, issuer) -> None:
        self.org = org
        org.seed_access()
        org.seed_entity_types()
        for t, parents in (("episode", ["project"]), ("shot", ["episode"]), ("asset", ["project"])):
            org.commands.execute(
                A, "entities.EntityType", "define", {"name": t, "title": t, "allowed_parents": parents}
            )
        org.catch_up()
        self.px = self.make("project", "PX", None)
        self.ep01, self.ep02 = self.make("episode", "EP01", self.px), self.make("episode", "EP02", self.px)
        self.sh010 = self.make("shot", "SH010", self.ep01, status="lighting", attributes={"frames": 100})
        self.sh020 = self.make("shot", "SH020", self.ep01, status="comp", attributes={"frames": 50})
        self.sh030 = self.make("shot", "SH030", self.ep02, status="lighting", attributes={"frames": 80})
        self.char = self.make("asset", "CHAR", self.px)
        self.ben = org.authenticator.authenticate(member_token(org, issuer, "ben", "member"))
        self.cy = org.authenticator.authenticate(member_token(org, issuer, "cy", "member"))
        for sub, obj, rel in (("ben", self.ep01, "editor"), ("cy", self.px, "viewer")):
            org.commands.execute(
                A,
                "access.Tuple",
                "grant",
                {"object": f"entity:{obj}", "relation": rel, "subject": f"user:{ISSUER}|{sub}"},
            )
        org.catch_up()

    def make(self, t: str, code: str, parent: str | None, **kw) -> str:
        payload = {"type": t, "code": code, "parent_id": parent, **kw}
        eid = self.org.commands.execute(A, "entities.Entity", "create", payload).aggregate_id
        self.org.catch_up()
        return eid

    def entity(self, command: str, eid: str, payload: dict | None = None) -> None:
        self.org.commands.execute(A, "entities.Entity", command, payload or {}, eid)
        self.org.catch_up()

    def create(
        self, root: str, members: list[str], *, type_: str = "dailies.review", name: str = "Week 50", who=A, **kw
    ):
        payload = {"type": type_, "root_id": root, "name": name, "members": members, **kw}
        cid = self.org.commands.execute(who, "entity_collections.EntityCollection", "create", payload).aggregate_id
        self.org.catch_up()
        return cid

    def change(self, cid: str, at: str, *ops: dict, who=A):
        res = self.org.commands.execute(
            who, "entity_collections.Level", "change", {"collection_id": cid, "entity_id": at, "operations": list(ops)}
        )
        self.org.catch_up()
        return res

    def q(self, who, name: str, params: dict):
        return self.org.queries.run(who, "entity_collections", name, params)

    def contents(self, cid: str, at: str, who=A) -> contract.CollectionContents:
        return self.q(who, "contents", {"collection_id": cid, "entity_id": at})

    def codes(self, cid: str, at: str, who=A) -> list[str]:
        return [m.entity.code for m in self.contents(cid, at, who).members]

    def view(self, root: str, criteria: dict, *, name: str = "Lighting", columns: list | None = None) -> str:
        payload = {"root_id": root, "name": name, "criteria": criteria, "columns": columns or []}
        vid = self.org.commands.execute(A, "entity_collections.EntityView", "create", payload).aggregate_id
        self.org.catch_up()
        return vid

    def seen(self, vid: str, at: str, who=A) -> list[str]:
        return [e.code for e in self.q(who, "view_contents", {"view_id": vid, "entity_id": at}).entities]

    def events(self, prefix: str = "entity_collections.") -> list[StoredEvent]:
        return [e for e in self.org.store.read(after=0, limit=10_000) if e.event_type.startswith(prefix)]


@pytest.fixture
def studio(org, issuer):
    return Studio(org, issuer)


def reason(excinfo) -> str | None:
    return getattr(excinfo.value, "reason", None)


# -- types ----------------------------------------------------------------------------------------


def test_types_are_published_with_their_schemas(studio):
    rows = {t.name: t for t in studio.q(studio.cy, "types", {})}
    assert set(rows) == {"entity_collections.basic", "dailies.review"}
    assert rows["dailies.review"].accepts == ["shot"] and rows["dailies.review"].module == "dailies"
    assert "status" in rows["entity_collections.basic"].member_schema["properties"]


def test_a_type_needs_models_with_defaults():
    class NoDefault(BaseModel):
        status: str

    with pytest.raises(TypeError, match="status of NoDefault has no default"):
        EntityCollectionType[Review, NoDefault]("x.y", title="Y")
    with pytest.raises(TypeError, match="no models"):
        EntityCollectionType("x.y", title="Y")
    with pytest.raises(ValueError, match="namespace"):
        EntityCollectionType[Review, ReviewItem]("Nope", title="Y")


# -- collections: create and refusals -----------------------------------------------------------


def test_create_with_members_in_order_and_attributes(studio):
    cid = studio.create(studio.px, [studio.sh020, studio.sh010], attributes={"reviewer": "dee"})
    c = studio.contents(cid, studio.px)
    assert [m.entity.code for m in c.members] == ["SH020", "SH010"]
    assert c.attributes == {"reviewer": "dee", "round": 1} and c.attribute_sources["reviewer"].label == "PX"
    assert c.members[0].attributes == {"status": "todo", "note": ""} and c.members[0].added_by.label == "PX"
    (created,) = studio.events("entity_collections.EntityCollection.Created")
    assert created.access_object == f"entity:{studio.px}" and created.data["members"] == [studio.sh020, studio.sh010]


@pytest.mark.parametrize(
    ("members", "kw", "why"),
    [
        (["CHAR"], {}, "entity_type_not_accepted"),
        (["SH010", "SH010"], {}, "already_member"),
        (["nope"], {}, "unknown_entity"),
        ([], {"type_": "nope.type"}, "unknown_collection_type"),
        ([], {"attributes": {"round": "x"}}, "invalid_value"),
        ([], {"attributes": {"colour": "x"}}, "unknown_field"),
    ],
)
def test_create_refusals_carry_a_reason(studio, members, kw, why):
    ids = {"CHAR": studio.char, "SH010": studio.sh010, "nope": "nope"}
    with pytest.raises(CommandRejected) as e:
        studio.create(studio.px, [ids[m] for m in members], **kw)
    assert reason(e) == why


def test_members_outside_the_root_and_names_taken_are_refused(studio):
    with pytest.raises(CommandRejected, match="not under the collection's root") as e:
        studio.create(studio.ep01, [studio.sh030])
    assert reason(e) == "member_outside_root"
    studio.create(studio.ep01, [studio.sh010])
    with pytest.raises(CommandRejected) as e:
        studio.create(studio.ep01, [], name="WEEK 50")
    assert reason(e) == "name_taken"
    studio.create(studio.ep02, [], name="Week 50")  # another root: fine


def test_write_permission_is_on_the_entity(studio):
    with pytest.raises(Forbidden):
        studio.create(studio.px, [], who=studio.ben)  # ben edits EP01 only
    cid = studio.create(studio.ep01, [studio.sh010], who=studio.ben)
    with pytest.raises(Forbidden):
        studio.change(cid, studio.ep01, {"op": "remove", "entity_id": studio.sh010}, who=studio.cy)
    assert studio.codes(cid, studio.sh010, who=studio.cy) == ["SH010"]  # cy views PX


# -- the fold ----------------------------------------------------------------------------------------


def test_levels_add_remove_and_move_for_their_subtree(studio):
    cid = studio.create(studio.px, [studio.sh010, studio.sh020])
    studio.change(cid, studio.ep01, {"op": "add", "entity_id": studio.sh030, "anchor": "first"})
    studio.change(cid, studio.sh010, {"op": "remove", "entity_id": studio.sh020})
    assert studio.codes(cid, studio.px) == ["SH010", "SH020"]
    assert studio.codes(cid, studio.ep01) == ["SH030", "SH010", "SH020"]
    assert studio.codes(cid, studio.sh010) == ["SH030", "SH010"]
    assert studio.codes(cid, studio.sh020) == ["SH030", "SH010", "SH020"]
    c = studio.contents(cid, studio.sh010)
    assert {m.entity.code: m.added_by.label for m in c.members} == {"SH030": "EP01", "SH010": "PX"}


def test_a_lower_move_survives_an_addition_above_and_a_lost_anchor_goes_last(studio):
    cid = studio.create(studio.px, [studio.sh010, studio.sh020])
    studio.change(cid, studio.ep01, {"op": "move", "entity_id": studio.sh020, "anchor": {"before": studio.sh010}})
    studio.change(cid, studio.px, {"op": "add", "entity_id": studio.sh030, "anchor": "first"})
    assert studio.codes(cid, studio.ep01) == ["SH030", "SH020", "SH010"]
    # the root removes SH010, the anchor of EP01's move: SH020 goes last, reported
    studio.change(cid, studio.ep01, {"op": "move", "entity_id": studio.sh030, "anchor": {"after": studio.sh010}})
    studio.change(cid, studio.px, {"op": "remove", "entity_id": studio.sh010})
    # at EP01: [SH030, SH020] from the root, then EP01's moves, both anchored on SH010: each
    # moved member goes to the end, and each skip is reported
    c = studio.contents(cid, studio.ep01)
    assert [m.entity.code for m in c.members] == ["SH020", "SH030"]
    assert [(i.label, i.reason) for i in c.ignored] == [
        ("EP01", "its anchor is not a member any more: placed at the end"),
        ("EP01", "its anchor is not a member any more: placed at the end"),
    ]


def test_attributes_cascade_per_field_and_member_attributes_per_member(studio):
    cid = studio.create(studio.px, [studio.sh010, studio.sh020], attributes={"reviewer": "dee"})
    studio.change(
        cid,
        studio.ep01,
        {"op": "set_attributes", "values": {"round": 2}},
        {"op": "set_member_attributes", "entity_id": studio.sh010, "values": {"status": "retake"}},
    )
    studio.change(
        cid, studio.sh010, {"op": "set_member_attributes", "entity_id": studio.sh010, "values": {"note": "x"}}
    )
    c = studio.contents(cid, studio.sh010)
    assert c.attributes == {"reviewer": "dee", "round": 2}
    assert c.attribute_sources["round"].label == "EP01" and c.attribute_sources["reviewer"].label == "PX"
    sh010 = c.members[0]
    assert sh010.attributes == {"status": "retake", "note": "x"}
    assert sh010.sources["status"].label == "EP01" and sh010.sources["note"].label == "SH010"
    studio.change(cid, studio.sh010, {"op": "unset_member_attributes", "entity_id": studio.sh010, "fields": ["note"]})
    studio.change(cid, studio.ep01, {"op": "unset_attributes", "fields": ["round"]})
    c = studio.contents(cid, studio.sh010)
    assert c.members[0].attributes == {"status": "retake", "note": ""} and c.attributes["round"] == 1


def test_a_removed_member_gets_its_attributes_back(studio):
    cid = studio.create(studio.px, [studio.sh010])
    studio.change(
        cid, studio.px, {"op": "set_member_attributes", "entity_id": studio.sh010, "values": {"status": "ok"}}
    )
    studio.change(cid, studio.px, {"op": "remove", "entity_id": studio.sh010})
    assert studio.codes(cid, studio.px) == []
    studio.change(cid, studio.px, {"op": "add", "entity_id": studio.sh010})
    assert studio.contents(cid, studio.px).members[0].attributes["status"] == "ok"


def test_archived_and_moved_out_members_are_hidden_while_so(studio):
    cid = studio.create(studio.ep01, [studio.sh010, studio.sh020])
    studio.entity("archive", studio.sh010)
    c = studio.contents(cid, studio.ep01)
    assert [m.entity.code for m in c.members] == ["SH020"] and any("archived" in i.reason for i in c.ignored)
    studio.entity("restore", studio.sh010)
    assert studio.codes(cid, studio.ep01) == ["SH010", "SH020"]  # back in place
    studio.entity("move", studio.sh020, {"parent_id": studio.ep02})
    assert studio.codes(cid, studio.ep01) == ["SH010"]
    studio.entity("move", studio.sh020, {"parent_id": studio.ep01})
    assert studio.codes(cid, studio.ep01) == ["SH010", "SH020"]


@pytest.mark.parametrize(
    ("op", "why"),
    [
        ({"op": "add", "entity_id": "SH010"}, "already_member"),
        ({"op": "remove", "entity_id": "SH030"}, "not_a_member"),
        ({"op": "move", "entity_id": "SH010", "anchor": {"before": "SH030"}}, "anchor_not_a_member"),
        ({"op": "set_member_attributes", "entity_id": "SH030", "values": {"status": "ok"}}, "not_a_member"),
        ({"op": "set_member_attributes", "entity_id": "SH010", "values": {"status": "nope"}}, "invalid_value"),
        ({"op": "add", "entity_id": "CHAR"}, "entity_type_not_accepted"),
    ],
)
def test_change_refusals_carry_a_reason_and_change_nothing(studio, op, why):
    ids = {"SH010": studio.sh010, "SH030": studio.sh030, "CHAR": studio.char}
    cid = studio.create(studio.px, [studio.sh010])
    op = {
        k: ({"before": ids[v["before"]]} if k == "anchor" else ids.get(v, v) if isinstance(v, str) else v)
        for k, v in op.items()
    }
    before = len(studio.events())
    with pytest.raises(CommandRejected) as e:
        studio.change(cid, studio.px, {"op": "add", "entity_id": studio.sh020}, op)
    assert reason(e) == why and len(studio.events()) == before  # all or nothing


def test_a_level_outside_the_root_is_refused(studio):
    cid = studio.create(studio.ep01, [studio.sh010])
    with pytest.raises(CommandRejected) as e:
        studio.change(cid, studio.ep02, {"op": "remove", "entity_id": studio.sh010})
    assert reason(e) == "level_outside_root"


def test_one_event_per_run_of_one_kind_typed_for_readers(studio):
    cid = studio.create(studio.px, [])
    studio.change(
        cid,
        studio.ep01,
        {"op": "add", "entity_id": studio.sh010},
        {"op": "add", "entity_id": studio.sh020, "anchor": "first"},
        {"op": "set_member_attributes", "entity_id": studio.sh010, "values": {"status": "ok"}},
        {"op": "move", "entity_id": studio.sh010, "anchor": "first"},
        {"op": "add", "entity_id": studio.sh030},
    )
    level_events = studio.events("entity_collections.Level.")
    assert [e.event_type.rsplit(".", 1)[1] for e in level_events] == [
        "MembersAdded",
        "MemberAttributesSet",
        "MembersMoved",
        "MembersAdded",
    ]
    added = typed(level_events[0], contract.MembersAdded)
    assert added.collection_type == "dailies.review" and added.root_id == studio.px and added.entity_id == studio.ep01
    assert [m.entity_id for m in added.members] == [studio.sh010, studio.sh020]
    assert added.members[1].anchor == "first" and added.stored.access_object == f"entity:{studio.ep01}"
    assert studio.codes(cid, studio.ep01) == ["SH010", "SH020", "SH030"]


def test_levels_list_each_level_for_editors(studio):
    cid = studio.create(studio.px, [studio.sh010], attributes={"reviewer": "dee"})
    studio.change(cid, studio.ep01, {"op": "add", "entity_id": studio.sh020}, who=studio.ben)
    rows = studio.q(studio.cy, "levels", {"collection_id": cid, "entity_id": studio.sh010})
    assert [r.label for r in rows] == ["PX", "EP01", "SH010"]
    assert rows[0].operations == [{"op": "add", "entity_id": studio.sh010, "anchor": "last"}]
    assert rows[0].attributes == {"reviewer": "dee"} and rows[1].operations[0]["entity_id"] == studio.sh020
    assert rows[1].changed_by == studio.ben.actor and rows[1].changed_by_name == "ben"  # a member's name


def test_level_history_says_who_changed_what_and_when(studio):
    cid = studio.create(studio.px, [studio.sh010], attributes={"reviewer": "dee"})
    studio.change(cid, studio.ep01, {"op": "add", "entity_id": studio.sh020}, who=studio.ben)
    studio.change(cid, studio.ep01, {"op": "remove", "entity_id": studio.sh020}, who=studio.ben)
    ep01 = studio.q(studio.cy, "level_history", {"collection_id": cid, "entity_id": studio.ep01})
    assert [(c.kind, c.by_name) for c in ep01] == [("MembersAdded", "ben"), ("MembersRemoved", "ben")]
    assert ep01[0].data == {"members": [{"entity_id": studio.sh020, "anchor": "last"}]}
    assert ep01[1].data == {"members": [studio.sh020]} and ep01[0].at <= ep01[1].at
    px = studio.q(studio.cy, "level_history", {"collection_id": cid, "entity_id": studio.px})
    assert [c.kind for c in px] == ["Created"]  # the root's first changes
    assert px[0].data == {"members": [studio.sh010], "attributes": {"reviewer": "dee"}}
    assert px[0].by_name is None  # the system created it: not a member


def test_rename_and_delete(studio):
    cid = studio.create(studio.ep01, [studio.sh010])
    studio.org.commands.execute(A, "entity_collections.EntityCollection", "rename", {"name": "Final"}, cid)
    studio.org.catch_up()
    assert studio.contents(cid, studio.ep01).name == "Final"
    studio.org.commands.execute(A, "entity_collections.EntityCollection", "delete", {}, cid)
    studio.org.catch_up()
    with pytest.raises(CommandRejected) as e:
        studio.contents(cid, studio.ep01)
    assert reason(e) == "collection_not_found"


def test_basic_has_a_status_and_notes(studio):
    cid = studio.create(studio.px, [studio.char, studio.sh010], type_="entity_collections.basic", name="Todo")
    studio.change(
        cid, studio.px, {"op": "set_member_attributes", "entity_id": studio.char, "values": {"status": "in_progress"}}
    )
    c = studio.contents(cid, studio.px)
    assert c.members[0].attributes == {"status": "in_progress", "notes": ""} and c.attributes == {}


# -- views ---------------------------------------------------------------------------------------------


def test_a_view_searches_below_the_entity_it_is_seen_from(studio):
    vid = studio.view(studio.px, {"type": "shot", "status": "lighting"})
    assert studio.seen(vid, studio.px) == ["SH010", "SH030"]
    assert studio.seen(vid, studio.ep01) == ["SH010"]
    assert studio.seen(vid, studio.sh010) == []  # a shot is not under itself
    studio.entity("change_status", studio.sh020, {"status": "lighting"})
    assert studio.seen(vid, studio.ep01) == ["SH010", "SH020"]  # live
    studio.entity("archive", studio.sh010)
    assert studio.seen(vid, studio.ep01) == ["SH020"]


def test_view_criteria_attributes_and_order(studio):
    vid = studio.view(
        studio.px,
        {
            "type": "shot",
            "attributes": [{"path": "frames", "op": "ge", "value": 80}],
            "order_by": ["-attributes.frames"],
        },
    )
    assert studio.seen(vid, studio.px) == ["SH010", "SH030"]
    studio.org.commands.execute(
        A,
        "entity_collections.EntityView",
        "set_criteria",
        {"criteria": {"types": ["shot"], "order_by": ["-code"]}},
        vid,
    )
    studio.org.catch_up()
    assert studio.seen(vid, studio.px) == ["SH030", "SH020", "SH010"]


def test_a_view_selects_from_a_collection_by_member_attributes(studio):
    week50 = studio.create(studio.px, [studio.sh020, studio.sh010, studio.sh030])
    studio.change(
        week50,
        studio.px,
        {"op": "set_member_attributes", "entity_id": studio.sh010, "values": {"status": "retake"}},
        {"op": "set_member_attributes", "entity_id": studio.sh020, "values": {"status": "retake"}},
    )
    criteria = EntityViewCriteria(
        type="shot", in_collections=[review.members_where(week50, status="retake")], order_by=["collection"]
    )
    vid = studio.view(studio.ep01, criteria.model_dump(mode="json"), name="Retakes")
    assert studio.seen(vid, studio.ep01) == ["SH020", "SH010"]  # the collection's order
    # the collection folded at the entity the view is seen from
    studio.change(
        week50, studio.sh010, {"op": "set_member_attributes", "entity_id": studio.sh010, "values": {"status": "ok"}}
    )
    assert studio.seen(vid, studio.ep01) == ["SH020", "SH010"]  # SH010's own level only counts below it
    studio.change(week50, studio.ep01, {"op": "remove", "entity_id": studio.sh020})
    assert studio.seen(vid, studio.ep01) == ["SH010"]
    # collection attributes: when they do not match, nothing matches
    vid2 = studio.view(
        studio.px,
        EntityViewCriteria(in_collections=[review.members_where(week50, collection={"round": 2})]).model_dump(
            mode="json"
        ),
        name="Round 2",
    )
    assert studio.seen(vid2, studio.px) == []
    studio.change(week50, studio.px, {"op": "set_attributes", "values": {"round": 2}})
    assert studio.seen(vid2, studio.px) == ["SH010", "SH020", "SH030"]


def test_members_where_checks_fields_and_values():
    with pytest.raises(ValueError, match="no field 'colour'"):
        review.members_where("c1", colour="red")
    with pytest.raises(ValueError, match="status='nope'"):
        review.members_where("c1", status="nope")
    with pytest.raises(ValueError, match="order_by 'collection' needs"):
        EntityViewCriteria(order_by=["collection"])


def test_view_sources_must_be_visible_and_a_deleted_source_is_reported(studio):
    below = studio.create(studio.ep01, [studio.sh010], name="EP01 only")
    with pytest.raises(CommandRejected) as e:
        studio.view(studio.px, {"in_collections": [{"collection_id": below}]})
    assert reason(e) == "source_not_visible"
    vid = studio.view(studio.sh010, {"in_collections": [{"collection_id": below}]})
    studio.org.commands.execute(A, "entity_collections.EntityCollection", "delete", {}, below)
    studio.org.catch_up()
    seen = studio.q(A, "view_contents", {"view_id": vid, "entity_id": studio.sh010})
    assert seen.entities == [] and "was deleted" in seen.problems[0]


def test_a_view_too_large_is_refused(studio, monkeypatch):
    vid = studio.view(studio.px, {"type": "shot"})
    monkeypatch.setattr(ec_server, "MAX_VIEW_RESULTS", 2)
    with pytest.raises(CommandRejected) as e:
        studio.seen(vid, studio.px)
    assert reason(e) == "view_too_large"


def test_view_table_columns_read_and_flag_edits_where_the_data_lives(studio):
    week50 = studio.create(studio.px, [studio.sh010])
    studio.org.commands.execute(
        A, "settings.Value", "set", {"entity_id": studio.ep01, "key": "dailies.shot", "values": {"fps": 25}}
    )
    studio.org.catch_up()
    columns = [
        {"kind": "entity", "field": "code"},
        {"kind": "attribute", "path": "frames"},
        {"kind": "settings", "key": "dailies.shot", "field": "fps"},
        {"kind": "collection", "collection_id": week50, "field": "status"},
    ]
    vid = studio.view(studio.px, {"type": "shot"}, columns=columns)
    table = studio.q(studio.ben, "view_table", {"view_id": vid, "entity_id": studio.ep01})
    rows = {r.entity.code: r.cells for r in table.rows}
    assert list(rows) == ["SH010", "SH020"]
    code, frames, fps, status = rows["SH010"]
    assert (code.value, frames.value, fps.value, status.value) == ("SH010", 100, 25, "todo")
    assert fps.source is not None and fps.source.label == "EP01"
    assert code.editable and frames.editable  # ben edits EP01's entities
    assert not fps.editable  # settings:write is for managers
    assert status.editable  # ben may write the collection at EP01
    assert rows["SH020"][3].present is False  # not a member
    assert rows["SH020"][3].addable and not rows["SH020"][3].editable  # ben may add it at EP01
    assert not status.addable  # already a member
    # cy views PX: the member role still grants entities:write org-wide (the transitional
    # rule, Org.decide), so cells say what the org would allow; neither settings nor the collection
    cy = studio.q(studio.cy, "view_table", {"view_id": vid, "entity_id": studio.ep01})
    assert [[c.editable for c in r.cells] for r in cy.rows] == [[True, True, False, False]] * 2
    assert not any(c.addable for r in cy.rows for c in r.cells)  # cy may not write the collection


def test_view_table_path_column_and_grouping(studio):
    columns = [{"kind": "entity", "field": "code"}, {"kind": "entity", "field": "path"}]
    vid = studio.view(studio.px, {"type": "shot"}, columns=columns)
    table = studio.q(studio.cy, "view_table", {"view_id": vid, "entity_id": studio.px})
    assert [r.cells[1].value for r in table.rows] == ["PX/EP01/SH010", "PX/EP01/SH020", "PX/EP02/SH030"]
    assert not any(r.cells[1].editable for r in table.rows)  # a path is never edited
    assert table.group_by == [] and table.grouped_by == [] and table.rows[0].groups == []

    # the view's default grouping: by status (comp before lighting), the view's order within
    status = {"kind": "entity", "field": "status"}
    studio.org.commands.execute(A, "entity_collections.EntityView", "set_group_by", {"group_by": [status]}, vid)
    studio.org.catch_up()
    table = studio.q(studio.cy, "view_table", {"view_id": vid, "entity_id": studio.px})
    assert [c.model_dump(exclude_defaults=True) for c in table.group_by] == [{"field": "status"}]
    assert [(r.groups[0].value, r.entity.code) for r in table.rows] == [
        ("comp", "SH020"),
        ("lighting", "SH010"),
        ("lighting", "SH030"),
    ]

    # grouped otherwise by the caller: frames (numbers), then not grouped
    frames = {"kind": "attribute", "path": "frames"}
    params = {"view_id": vid, "entity_id": studio.px, "group_by": [frames]}
    table = studio.q(studio.cy, "view_table", params)
    assert [r.entity.code for r in table.rows] == ["SH020", "SH030", "SH010"]  # 50, 80, 100
    assert [c.model_dump(exclude_defaults=True) for c in table.group_by] == [{"field": "status"}]  # unchanged
    table = studio.q(studio.cy, "view_table", {**params, "group_by": []})
    assert table.grouped_by == [] and [r.entity.code for r in table.rows] == ["SH010", "SH020", "SH030"]

    [changed] = [e for e in studio.events() if e.event_type.endswith("GroupByChanged")]
    assert changed.data["group_by"] == [{"kind": "entity", "field": "status", "title": ""}]


def test_view_table_shows_other_columns_for_one_call(studio):
    vid = studio.view(studio.px, {"type": "shot"}, columns=[{"kind": "entity", "field": "code"}])
    params = {"view_id": vid, "entity_id": studio.px}
    table = studio.q(studio.cy, "view_table", params)
    assert [c.model_dump(exclude_defaults=True) for c in table.shown_columns] == [{"field": "code"}]
    assert [len(r.cells) for r in table.rows] == [1, 1, 1]

    shown = [{"kind": "attribute", "path": "frames"}, {"kind": "entity", "field": "code"}]
    table = studio.q(studio.cy, "view_table", {**params, "columns": shown})
    assert [[c.value for c in r.cells] for r in table.rows] == [[100, "SH010"], [50, "SH020"], [80, "SH030"]]
    assert [c.model_dump(exclude_defaults=True) for c in table.columns] == [{"field": "code"}]  # the view's, unchanged
    assert not [e for e in studio.events() if e.event_type.endswith("ColumnsChanged")]


def test_a_group_by_collection_must_be_visible_from_the_root(studio):
    below = studio.create(studio.ep01, [studio.sh010], name="EP01 only")
    vid = studio.view(studio.px, {"type": "shot"})
    payload = {"group_by": [{"kind": "collection", "collection_id": below, "field": "status"}]}
    with pytest.raises(CommandRejected) as e:
        studio.org.commands.execute(A, "entity_collections.EntityView", "set_group_by", payload, vid)
    assert reason(e) == "source_not_visible"


# -- listing ----------------------------------------------------------------------------------------------


def test_list_what_an_entity_sees_and_what_contains_an_entity(studio):
    at_px = studio.create(studio.px, [studio.sh010], name="All")
    at_ep01 = studio.create(studio.ep01, [], name="EP01 review")
    at_ep02 = studio.create(studio.ep02, [studio.sh030], name="EP02 review")
    vid = studio.view(studio.px, {"type": "shot", "status": "lighting"})

    def names(**params):
        return [r.name for r in studio.q(studio.cy, "list", {"entity_id": studio.sh010, **params})]

    assert names() == ["All", "EP01 review", "Lighting"]
    assert names(kind="view") == ["Lighting"]
    assert names(containing=studio.sh010) == ["All"]  # a shot is not under itself for the view
    studio.change(at_ep01, studio.ep01, {"op": "add", "entity_id": studio.sh010})
    assert names(containing=studio.sh010, kind="collection") == ["All", "EP01 review"]
    sub = [r.name for r in studio.q(studio.cy, "list", {"entity_id": studio.px, "scope": "subtree"})]
    assert sub == ["All", "EP01 review", "EP02 review", "Lighting"]
    held = studio.q(studio.cy, "list", {"entity_id": studio.ep01, "containing": studio.sh010})
    assert {r.name for r in held} == {"All", "EP01 review", "Lighting"}
    assert {r.id for r in held} == {at_px, at_ep01, vid} and at_ep02 not in {r.id for r in held}
    assert studio.q(studio.cy, "list", {"entity_id": studio.px, "type": "entity_collections.basic"}) == []


# -- the client library against the org ------------------------------------------------------------------


def test_the_client_library_against_the_org(studio, issuer, client):
    from tgzr.libs.entity_collections import EntityCollections, EntityTypeNotAccepted, EntityViews, NotAMember
    from tgzr.orgs.connect import OrgSession, StaticToken

    session = OrgSession("http://testserver", StaticToken(issuer.token(sub="ben")), client)  # ben edits EP01
    cols, views = EntityCollections(session), EntityViews(session)
    week50 = cols.create(review, on=studio.ep01, name="Week 50", members=[studio.sh020], attributes=Review(round=2))
    with cols.edit(week50, at=studio.ep01) as e:
        e.add(studio.sh010, first=True)
        e[studio.sh020].status = "retake"
        e.order = [studio.sh020, studio.sh010]
    contents = cols.get(week50, at=studio.sh010)  # read your writes
    assert [m.entity.code for m in contents] == ["SH020", "SH010"]
    assert contents.attributes.round == 2 and contents[0].attributes.status == "retake"
    with pytest.raises(EntityTypeNotAccepted), cols.edit(week50, at=studio.ep01) as e:
        e.add(studio.ep01)  # checked by the org when sent: an episode
    with pytest.raises(NotAMember), cols.edit(week50, at=studio.ep01) as e:
        e.remove(studio.sh030)  # checked before sending
    assert [r.name for r in cols.list(at=studio.sh010, type=review, containing=studio.sh010)] == ["Week 50"]
    retakes = views.create(
        on=studio.ep01,
        name="Retakes",
        criteria=EntityViewCriteria(in_collections=[review.members_where(week50, status="retake")]),
    )
    assert [e.code for e in views.get(retakes, at=studio.ep01)] == ["SH020"]


def test_skipped_changes_name_their_entities_by_path(studio):
    """Skipped changes ("already a member", "not a member any more") name the entity by its path."""
    cid = studio.create(studio.px, [studio.sh010])
    studio.change(cid, studio.ep01, {"op": "add", "entity_id": studio.sh020})
    studio.change(cid, studio.ep01, {"op": "remove", "entity_id": studio.sh010})
    studio.change(cid, studio.px, {"op": "add", "entity_id": studio.sh020})  # added above since
    studio.change(cid, studio.px, {"op": "remove", "entity_id": studio.sh010})  # removed above too
    c = studio.contents(cid, studio.ep01)
    assert [(i.label, i.what, i.reason) for i in c.ignored] == [
        ("EP01", "add PX / EP01 / SH020", "already a member (added above since)"),
        ("EP01", "remove PX / EP01 / SH010", "not a member any more"),
    ]

"""tgzr.libs.entity_collections over its FakeOrg (V3-D66): typed contents, the editor, views,
errors. The same client against a real org: the module's tests."""

from __future__ import annotations

import itertools
import random
from typing import Literal

import pytest
from pydantic import BaseModel
from tgzr.libs.entity_collections import (
    AlreadyMember,
    EntityCollectionError,
    EntityCollectionNotFound,
    EntityCollections,
    EntityTypeNotAccepted,
    EntityViews,
    MemberOutsideRoot,
    NotAMember,
    OrderMismatch,
    SourceNotVisible,
    UnknownEntityCollectionType,
    WrongEntityCollectionType,
    fewest_moves,
)
from tgzr.libs.entity_collections.testing import FakeOrg
from tgzr.orgs.modules.entity_collections.contract import (
    EntityCollectionType,
    EntityViewCriteria,
    basic,
)
from tgzr.orgs.modules.entity_collections.fold import MemberOrder


class Review(BaseModel):
    reviewer: str = ""
    round: int = 1


class ReviewItem(BaseModel):
    status: Literal["todo", "ok", "retake"] = "todo"
    note: str = ""


review = EntityCollectionType[Review, ReviewItem]("dailies.review", title="Review", accepts=("shot",))


class Tree:
    def __init__(self) -> None:
        self.org = FakeOrg(types=[review])
        add = self.org.add
        self.px = add("project", "PX")
        self.ep01, self.ep02 = add("episode", "EP01", self.px), add("episode", "EP02", self.px)
        self.sh010 = add("shot", "SH010", self.ep01, status="lighting")
        self.sh020 = add("shot", "SH020", self.ep01, status="comp")
        self.sh030 = add("shot", "SH030", self.ep01, status="lighting")
        self.sh040 = add("shot", "SH040", self.ep02, status="lighting")
        self.char = add("asset", "CHAR", self.px)
        self.cols = EntityCollections(self.org)
        self.views = EntityViews(self.org)

    def codes(self, contents) -> list[str]:
        return [m.entity.code for m in contents]


@pytest.fixture
def t() -> Tree:
    return Tree()


def test_create_get_typed(t):
    week50 = t.cols.create(
        review, on=t.px, name="Week 50", members=[t.sh020, t.sh010], attributes=Review(reviewer="dee")
    )
    assert week50.type is review and week50.name == "Week 50"
    contents = t.cols.get(week50, at=t.sh010)
    assert isinstance(contents.attributes, Review) and contents.attributes.reviewer == "dee"
    assert t.codes(contents) == ["SH020", "SH010"] and len(contents) == 2
    assert contents[0].attributes == ReviewItem() and contents.index(t.sh010) == 1
    assert t.sh020 in contents and t.sh040 not in contents and contents.get(t.sh040) is None
    assert contents.explain.attribute_sources["reviewer"].label == "PX"
    # only the fields given are stored at the root
    assert t.org.commands[0][1]["attributes"] == {"reviewer": "dee"}


def test_edit_sends_one_command_at_the_end(t):
    week50 = t.cols.create(review, on=t.px, name="Week 50", members=[t.sh010, t.sh020])
    with t.cols.edit(week50, at=t.ep01) as e:
        e.add(t.sh030, before=t.sh020)
        e.remove(t.sh010)
        e.attributes.reviewer = "dee"
        e.attributes.round = 2
        e[t.sh020].status = "ok"
        e[t.sh020].note = "nice"
        assert e.members == [t.sh030, t.sh020] and e.attributes.round == 2
    sent = [c for c in t.org.commands if c[0] == "entity_collections.Level.change"]
    assert len(sent) == 1
    assert [o["op"] for o in sent[0][1]["operations"]] == ["add", "remove", "set_attributes", "set_member_attributes"]
    contents = t.cols.get(week50, at=t.sh020)
    assert t.codes(contents) == ["SH030", "SH020"]
    assert contents.attributes == Review(reviewer="dee", round=2)
    assert contents[1].attributes == ReviewItem(status="ok", note="nice")
    assert contents[1].sources["status"].label == "EP01"
    assert t.codes(t.cols.get(week50, at=t.px)) == ["SH010", "SH020"]  # the root is unchanged


def test_an_error_in_the_block_sends_nothing(t):
    week50 = t.cols.create(review, on=t.px, name="Week 50", members=[t.sh010])
    with pytest.raises(RuntimeError), t.cols.edit(week50, at=t.px) as e:
        e.remove(t.sh010)
        raise RuntimeError("changed my mind")
    assert t.codes(t.cols.get(week50, at=t.px)) == ["SH010"]


def test_editor_refuses_where_the_call_is_made(t):
    week50 = t.cols.create(review, on=t.px, name="Week 50", members=[t.sh010])
    with t.cols.edit(week50, at=t.px) as e:
        with pytest.raises(AlreadyMember):
            e.add(t.sh010)
        with pytest.raises(NotAMember):
            e.remove(t.sh020)
        with pytest.raises(NotAMember) as exc:
            e.move(t.sh010, after=t.sh030)
        assert exc.value.reason == "anchor_not_a_member"
        with pytest.raises(NotAMember):
            e[t.sh020].status = "ok"
        with pytest.raises(EntityCollectionError) as exc:
            e[t.sh010].status = "nope"
        assert exc.value.reason == "invalid_value"
        with pytest.raises(AttributeError, match="no field 'colour'"):
            e.attributes.colour = "red"
        with pytest.raises(ValueError, match="give one of"):
            e.add(t.sh020, first=True, before=t.sh010)
    assert not [c for c in t.org.commands if c[0] == "entity_collections.Level.change"]  # nothing to send


def test_org_refusals_become_typed_errors(t):
    with pytest.raises(EntityTypeNotAccepted):
        t.cols.create(review, on=t.px, name="A", members=[t.char])
    with pytest.raises(MemberOutsideRoot):
        t.cols.create(review, on=t.ep01, name="A", members=[t.sh040])
    other = EntityCollectionType[Review, ReviewItem]("other.review", title="Other")
    with pytest.raises(UnknownEntityCollectionType):
        t.cols.create(other, on=t.px, name="A")
    week50 = t.cols.create(review, on=t.px, name="Week 50")
    with pytest.raises(WrongEntityCollectionType):
        t.cols.get(other.ref(week50.id), at=t.px)
    t.cols.delete(week50)
    with pytest.raises(EntityCollectionNotFound):
        t.cols.get(week50, at=t.px)
    with pytest.raises(EntityCollectionNotFound):
        t.cols.rename(week50, "B")


def test_order_is_sent_as_the_fewest_moves(t):
    members = [t.sh010, t.sh020, t.sh030, t.sh040]
    week50 = t.cols.create(review, on=t.px, name="Week 50", members=members)
    with t.cols.edit(week50, at=t.px) as e:
        with pytest.raises(OrderMismatch, match="missing"):
            e.order = [t.sh010]
        e.order = [t.sh040, t.sh010, t.sh020, t.sh030]
    (sent,) = [c for c in t.org.commands if c[0] == "entity_collections.Level.change"]
    assert sent[1]["operations"] == [{"op": "move", "entity_id": t.sh040, "anchor": "first"}]
    assert [m.entity.id for m in t.cols.get(week50, at=t.px)] == [t.sh040, t.sh010, t.sh020, t.sh030]


def test_fewest_moves_reaches_any_order():
    rng = random.Random(7)
    for n in range(0, 8):
        items = [f"e{i}" for i in range(n)]
        for target in itertools.islice(itertools.permutations(items), 60):
            order = MemberOrder(items)
            moves = fewest_moves(items, list(target))
            for eid, anchor in moves:
                assert order.apply({"op": "move", "entity_id": eid, "anchor": anchor}) is None
            assert order.members == list(target)
        shuffled = items[:]
        rng.shuffle(shuffled)
        assert len(fewest_moves(items, shuffled)) <= max(0, n - 1)


def test_unset_goes_back_to_the_level_above(t):
    week50 = t.cols.create(review, on=t.px, name="Week 50", members=[t.sh010])
    with t.cols.edit(week50, at=t.px) as e:
        e[t.sh010].status = "retake"
    with t.cols.edit(week50, at=t.ep01) as e:
        e[t.sh010].status = "ok"
    with t.cols.edit(week50, at=t.ep01) as e:
        e.unset_member_attributes(t.sh010, "status")
        with pytest.raises(AttributeError):
            e.unset_attributes("colour")
    assert t.cols.get(week50, at=t.sh010)[0].attributes.status == "retake"


def test_list_untyped_and_typed(t):
    week50 = t.cols.create(review, on=t.px, name="Week 50", members=[t.sh010])
    t.cols.create(basic, on=t.ep01, name="Todo", members=[t.sh020])
    assert [r.name for r in t.cols.list(at=t.sh010)] == ["Week 50", "Todo"]
    (typed,) = t.cols.list(at=t.sh010, type=review)
    assert typed == week50 and typed.type is review
    assert [r.name for r in t.cols.list(at=t.ep01, containing=t.sh010)] == ["Week 50"]
    untyped = t.cols.get_untyped(week50.id, at=t.px)
    assert untyped.attributes == {"reviewer": "", "round": 1} and untyped[0].attributes["status"] == "todo"


def test_views_seen_from_an_entity(t):
    vid = t.views.create(on=t.px, name="Lighting", criteria=EntityViewCriteria(type="shot", status="lighting"))
    assert [e.code for e in t.views.get(vid, at=t.px)] == ["SH010", "SH030", "SH040"]
    assert [e.code for e in t.views.get(vid, at=t.ep01)] == ["SH010", "SH030"]
    t.org.update(t.sh030, archived=True)
    assert t.sh030 not in t.views.get(vid, at=t.ep01)
    week50 = t.cols.create(review, on=t.px, name="Week 50", members=[t.sh040, t.sh020, t.sh010])
    with t.cols.edit(week50, at=t.px) as e:
        e[t.sh040].status = "retake"
        e[t.sh010].status = "retake"
    criteria = EntityViewCriteria(
        in_collections=[review.members_where(week50, status="retake")], order_by=["collection"]
    )
    t.views.set_criteria(vid, criteria)
    assert [e.code for e in t.views.get(vid, at=t.px)] == ["SH040", "SH010"]
    assert [r.name for r in t.views.list(at=t.ep01, containing=t.sh010)] == ["Lighting"]
    below = t.cols.create(review, on=t.ep01, name="Below")
    with pytest.raises(SourceNotVisible):
        t.views.create(on=t.px, name="Bad", criteria=EntityViewCriteria(in_collections=[{"collection_id": below.id}]))

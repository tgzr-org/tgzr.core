"""Module API 3.1 (V3-D89): statements between orgs, linked orgs and their modules, people's
identities, and entity types a module declares and fills."""

from __future__ import annotations

import pytest
from org_conftest import ISSUER, add_member, sync_members
from tgzr.orgs.contract.builtins import entities
from tgzr.orgs.contract.events import DomainEvent
from tgzr.orgs.contract.refs import CommandRef
from tgzr.orgs.org.auth import system_principal
from tgzr.orgs.org.modules import (
    CommandCtx,
    CommandRejected,
    DefineEntityType,
    Module,
    NoPayload,
    OrgAggregate,
    OrgUnreachable,
    ReactionCtx,
    event,
)
from tgzr.orgs.org.modules.context import OwnershipError
from xorg_helpers import link, start_org, wait_until

A = system_principal("test")


class Opened(DomainEvent):
    TOPIC = "shelf.Shelf.Opened"


class Shelf(OrgAggregate):
    TOPIC = "shelf.Shelf"

    @event(Opened)
    def __init__(self) -> None: ...


open_shelf = CommandRef[NoPayload]("shelf.Shelf.open", creates=True)


def make_module() -> Module:
    module = Module(
        namespace="shelf",
        version="1.2.0",
        publisher="platform",
        org_api=">=3.1,<4",
        entity_types=[DefineEntityType(name="shelf", title="Shelf", allowed_parents=["org"])],
        permissions={"shelf:open": {"org": "admin"}},
    )
    module.aggregate(Shelf, read_permission="shelf:open")

    @module.command(open_shelf, aggregate=Shelf, permission="shelf:open")
    def open_(ctx: CommandCtx, payload: NoPayload) -> Shelf:
        return Shelf()

    @module.reaction("shelf.Shelf.Opened")
    def on_opened(ctx: ReactionCtx, ev) -> None:
        ctx.dispatch_entity(entities.create_entity, {"type": "shelf", "code": ev.stream_id[:8], "name": "Mine"})

    return module


@pytest.fixture
def first_party_modules():
    return [make_module()]


def rows(org):
    org.catch_up()
    return org.queries.run(A, "entities", "children", {})


def test_a_module_creates_entities_of_its_own_type(org):
    org.seed_entity_types()
    assert org.seed_entity_types() == []  # once
    org.catch_up()
    assert "shelf" in {t.name for t in org.queries.run(A, "entities", "types", {})}
    org.commands.execute(A, "shelf.Shelf", "open", {})
    org.catch_up()
    assert [(r.type, r.name) for r in rows(org)] == [("shelf", "Mine")]


def test_a_removed_type_is_not_defined_again(org):
    from tgzr.orgs.org.builtin.entities import type_id

    org.seed_entity_types()
    org.catch_up()
    org.commands.execute(A, "entities.EntityType", "remove", {}, type_id("shelf"))
    assert org.seed_entity_types() == []


def test_only_its_own_types(org):
    org.seed_entity_types()
    org.catch_up()
    folder = org.commands.execute(A, "entities.Entity", "create", {"type": "folder", "code": "F"}).aggregate_id
    module_ctx = org.commands.module_context("shelf")
    ctx = ReactionCtx(module_ctx, system_principal("reaction:shelf", ("shelf:*",)), None)  # type: ignore[arg-type]
    with pytest.raises(OwnershipError, match="'folder'"):
        ctx.dispatch_entity(entities.create_entity, {"type": "folder", "code": "G"})
    with pytest.raises(OwnershipError, match="'folder'"):
        ctx.dispatch_entity(entities.archive_entity, {}, folder)
    with pytest.raises(OwnershipError, match="entities.Entity"):
        ctx.dispatch_entity(entities.remove_type, {}, folder)


def test_people_by_actor(org):
    mia = add_member(org, "mia", "member")
    org.catch_up()
    ctx = org.commands.module_context("shelf")
    assert ctx.member_actors([mia, "nobody"]) == {mia: f"{ISSUER}|mia"}
    names = ctx.actor_names([f"{ISSUER}|mia", f"{ISSUER}|stranger", "org|reaction:x"])
    assert list(names) == [f"{ISSUER}|mia"] and names[f"{ISSUER}|mia"]
    # No name from the identity provider: the org keeps the email as the name, which is not told.
    who = system_principal("members")
    nameless = {"name": "mia@test.example", "email": "mia@test.example"}
    org.commands.execute(who, "org.Member", "refresh_profile", nameless, mia)
    sync_members(org)
    assert ctx.actor_names([f"{ISSUER}|mia"]) == {}


@pytest.fixture
def two(tmp_path, issuer):
    a = start_org(tmp_path, issuer, "bank", [make_module()])
    b = start_org(tmp_path, issuer, "shop", [make_module()])
    c = start_org(tmp_path, issuer, "other", [make_module()])
    yield a, b, c
    for live in (c, b, a):
        live.stop()


def ctx_of(live):
    return live.org.commands.module_context("shelf")


def test_statements_between_orgs(two):
    bank, shop, other = two
    token = ctx_of(bank).sign_statement(shop.url, {"sub": "mia", "amount": 10})
    claims = ctx_of(shop).verify_statement(token, org=bank.url + "/", module="shelf")
    assert (claims["sub"], claims["amount"], claims["iss"]) == ("mia", 10, bank.url)
    # Another module, another org's, for another org, altered: refused.
    for org, module, tok in (
        (bank.url, "points", token),
        (other.url, "shelf", token),
        (bank.url, "shelf", ctx_of(bank).sign_statement(other.url, {"sub": "mia"})),
        (bank.url, "shelf", ctx_of(other).sign_statement(shop.url, {"sub": "mia"})),
        (bank.url, "shelf", token[:-4] + "AAAA"),
        (bank.url, "shelf", "nonsense"),
    ):
        with pytest.raises(CommandRejected) as e:
            ctx_of(shop).verify_statement(tok, org=org, module=module)
        assert e.value.reason == "invalid_statement"
    # A statement is not a token: it opens nothing at the org that signed it.
    r = bank.http.get(bank.url + "/me", headers={"authorization": f"Bearer {token}"})
    assert r.status_code == 401
    # An org may state things to itself.
    own = ctx_of(bank).sign_statement(bank.url, {"n": 1})
    assert ctx_of(bank).verify_statement(own, org=bank.url, module="shelf")["n"] == 1
    with pytest.raises(ValueError, match="iss"):
        ctx_of(bank).sign_statement(shop.url, {"iss": other.url})


def test_a_service_token_is_not_a_statement(two):
    bank, shop, _ = two
    token, _exp = bank.org.service_tokens.issue("svc")
    with pytest.raises(CommandRejected, match="not a statement"):
        ctx_of(shop).verify_statement(token, org=bank.url, module="shelf")


def test_linked_orgs_and_their_modules(two):
    bank, shop, _ = two
    ctx = ctx_of(shop)
    assert ctx.org_url == shop.url and ctx.linked_orgs() == {}
    link(shop, bank, accept={})
    wait_until(lambda: ctx.linked_orgs() == {bank.url: "bank"}, what="the link")
    assert ctx.org_modules(bank.url)["shelf"] == "1.2.0"
    assert ctx.org_modules()["shelf"] == "1.2.0"
    with pytest.raises(OrgUnreachable):
        ctx.org_modules("http://127.0.0.1:9")

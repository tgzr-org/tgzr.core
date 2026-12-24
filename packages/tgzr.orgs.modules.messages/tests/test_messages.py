"""The messages module (V3-D45): sending to members and groups, deliveries, read receipts,
categories, archive, filters, access and erasure."""

from __future__ import annotations

import json

import pytest
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.messages.server
import tgzr.orgs.modules.tasks.server
from org_conftest import *  # noqa: F403 - the org fixtures (org, issuer...)
from org_conftest import ISSUER, member_token
from tgzr.libs.nice.tools.remote_ui import RemoteUI
from tgzr.orgs.org.auth import Forbidden, system_principal
from tgzr.orgs.org.modules import CommandRejected

A = system_principal("test")


@pytest.fixture
def first_party_modules():
    return [
        tgzr.orgs.modules.directory.server.module,
        tgzr.orgs.modules.tasks.server.module,
        tgzr.orgs.modules.messages.server.module,
    ]


class Member:
    def __init__(self, org, issuer, sub: str, *roles: str) -> None:
        self.org = org
        self.principal = org.authenticator.authenticate(member_token(org, issuer, sub, *roles))
        self.id = org.member_book.by_identity(ISSUER, sub).id
        self.sub = sub

    def send(self, to: list[str], subject: str, body: str = "", **kw) -> str:
        res = self.org.commands.execute(
            self.principal, "messages.Message", "send", {"to": to, "subject": subject, "body": body, **kw}
        )
        self.org.catch_up()  # the fan-out reaction delivers
        return res.aggregate_id

    def do(self, command: str, delivery_id: str, payload: dict | None = None) -> None:
        self.org.commands.execute(self.principal, "messages.Delivery", command, payload or {}, delivery_id)
        self.org.catch_up()

    def q(self, name: str, params: dict | None = None):
        return self.org.queries.run(self.principal, "messages", name, params or {})

    def inbox(self, **filter_):
        return self.q("inbox", {"filter": filter_})


@pytest.fixture
def people(org, issuer):
    org.seed_access()  # org:self#member@* : what a started org writes (every member is a member)
    ada, ben, cy = Member(org, issuer, "ada"), Member(org, issuer, "ben"), Member(org, issuer, "cy")
    org.commands.execute(
        A, "access.Tuple", "grant", {"object": "group:layout", "relation": "member", "subject": f"user:{ISSUER}|ben"}
    )
    org.commands.execute(
        A, "access.Tuple", "grant", {"object": "group:layout", "relation": "member", "subject": f"user:{ISSUER}|cy"}
    )
    org.catch_up()
    return ada, ben, cy


def test_send_to_a_member_and_a_group(people):
    ada, ben, cy = people
    mid = ada.send([f"member:{ben.id}", "group:layout"], "Dailies", "See **SH010**", tags=["review"])
    # ben is named and in the group: one delivery each
    [b], [c] = ben.inbox(), cy.inbox()
    assert (b.message_id, b.subject, b.body, b.tags, b.read) == (mid, "Dailies", "See **SH010**", ["review"], False)
    assert b.sender == ada.id and b.sender_name == "ada" and c.message_id == mid
    assert ada.inbox() == []
    [s] = ada.q("outbox")
    assert s.to == [f"member:{ben.id}", "group:layout"] and s.to_names == ["ben", "group:layout"]


def test_read_receipts_show_delivered_and_first_read_only(people):
    ada, ben, cy = people
    mid = ada.send([f"member:{ben.id}", f"member:{cy.id}"], "Notes")
    [b] = ben.inbox()
    ben.do("mark_read", b.id)
    ben.do("mark_unread", b.id)
    ben.do("mark_read", b.id)
    ben.do("set_category", b.id, {"category": "done"})
    receipts = {r.name: r for r in ada.q("sent", {"id": mid}).receipts}
    assert set(receipts) == {"ben", "cy"}
    assert receipts["ben"].first_read_at is not None and receipts["cy"].first_read_at is None
    first = receipts["ben"].first_read_at
    ben.do("mark_unread", b.id)
    ben.do("mark_read", b.id)
    assert ada.q("sent", {"id": mid}).receipts[0].first_read_at == first  # the first read stays
    assert not hasattr(receipts["ben"], "category")  # the recipient's filing stays theirs


def test_categories_archive_and_unread_counts(people, org):
    ada, ben, _cy = people
    for subject in ("One", "Two", "Three"):
        ada.send([f"member:{ben.id}"], subject)
    one, two, three = sorted(ben.inbox(), key=lambda r: r.subject or "")[0:3]
    ben.do("set_category", one.id, {"category": "work"})
    ben.do("archive", two.id)
    counts = ben.q("unread_counts")
    assert counts.total == 2 and counts.by_category == {"work": 1, "": 1}  # archived never counts
    assert ben.q("categories") == ["work"]
    assert [r.subject for r in ben.inbox(category="work")] == ["One"]
    assert len(ben.inbox(include_archived=True)) == 3 and len(ben.inbox()) == 2
    ben.do("mark_read", three.id)
    assert [r.subject for r in ben.inbox(unread_only=True)] == ["One"]
    # the desktop badge: unread, not archived
    attention = org.queries.run(ben.principal, "org", "attention", {})
    assert attention.by_module.get("messages") == 1  # unread, not archived: "One" only


def test_search_filters(people):
    ada, ben, _cy = people
    ada.send([f"member:{ben.id}"], "Layout notes", "the camera moves", tags=["layout", "urgent"])
    ada.send([f"member:{ben.id}"], "Lunch", "pizza")
    assert [r.subject for r in ben.inbox(text="camera")] == ["Layout notes"]
    assert [r.subject for r in ben.inbox(text="ADA")] == ["Lunch", "Layout notes"]  # the sender's name
    assert [r.subject for r in ben.inbox(subject="lunch")] == ["Lunch"]
    assert [r.subject for r in ben.inbox(tags=["urgent"])] == ["Layout notes"]
    assert ben.inbox(**{"from": "nobody"}) == []


def test_only_the_recipient_acts_on_a_delivery(people):
    ada, ben, cy = people
    ada.send([f"member:{ben.id}"], "Private")
    [b] = ben.inbox()
    with pytest.raises(Exception, match=b.id):  # not found, as for an id that does not exist
        cy.do("mark_read", b.id)
    with pytest.raises(Exception):  # noqa: B017 - nor the sender
        ada.do("archive", b.id)
    with pytest.raises(Forbidden):  # nor deliver: the module's own command
        ben.org.commands.execute(
            ben.principal, "messages.Delivery", "deliver", {"message_id": b.message_id, "recipient": ben.id}
        )


def test_deliveries_events_reach_their_owner_only(people, org):
    """Each copy's events carry user:<owner>: the stream gives a member their own only."""
    from tgzr.orgs.eventstore import EventFilter
    from tgzr.orgs.org.api.access import read_scope

    ada, ben, cy = people
    ada.send([f"member:{ben.id}"], "For ben")
    scope = read_scope(org, cy.principal, EventFilter.of(stream_types=["messages.Delivery"]))
    assert scope is not None and scope.user_object == f"user:{cy.id}"
    deliveries = [e for e in org.store.read(after=0, limit=1000) if e.stream_type == "messages.Delivery"]
    assert {e.access_object for e in deliveries} == {f"user:{ben.id}"}


def test_remote_ui_bodies_need_the_permission(people, org, issuer):
    ada, ben, _cy = people
    ui_ = RemoteUI()
    ui_.button("Approve", on_click=ui_.actions.command("tasks.Assignment.complete", "t1"))
    body = json.dumps(ui_.dump())
    with pytest.raises(CommandRejected, match="messages:send_ui"):
        ada.send([f"member:{ben.id}"], "Approve?", body, body_format="remote_ui")
    # messages:send_ui is for org admins and the holders of org:self#messages:ui_sender.
    bot = Member(org, issuer, "bot")
    org.commands.execute(
        A,
        "access.Tuple",
        "grant",
        {"object": "org:self", "relation": "messages:ui_sender", "subject": f"user:{ISSUER}|bot"},
    )
    org.catch_up()
    bot.send([f"member:{ben.id}"], "Approve?", body, body_format="remote_ui", sender_label="Review bot")
    [m] = ben.inbox()
    assert m.body_format == "remote_ui" and json.loads(m.body or "")["elements"]
    with pytest.raises(CommandRejected, match="not a valid remote UI"):
        bot.send([f"member:{ben.id}"], "Broken", "{not json", body_format="remote_ui")


def test_unknown_recipients_are_refused(people):
    ada, _ben, _cy = people
    with pytest.raises(CommandRejected, match="not active members"):
        ada.send(["member:nobody"], "Hi")
    with pytest.raises(CommandRejected, match="no active member"):
        ada.send(["group:empty"], "Hi")


def test_erasing_a_member_erases_their_copies_only(people, org):
    ada, ben, cy = people
    ada.send([f"member:{ben.id}", f"member:{cy.id}"], "Secret plans", "the body")
    org.erase_subject(ben.id)
    org.catch_up()
    assert ben.org.queries.run(cy.principal, "messages", "inbox", {})[0].subject == "Secret plans"
    [s] = ada.q("outbox")
    assert s.subject == "Secret plans"  # the sender's copy is the sender's

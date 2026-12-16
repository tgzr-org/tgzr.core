"""Built-in terms of use (V3-D78): named terms, versions, agreements, require_agreement."""

from __future__ import annotations

import pytest
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.tasks.server
from org_conftest import ISSUER, member_token
from pydantic import BaseModel
from tgzr.orgs.contract import CommandRef
from tgzr.orgs.org.auth import Principal, system_principal
from tgzr.orgs.org.modules import CommandCtx, CommandRejected, Module, OrgAggregate, event

ADMIN = system_principal("test")


class Post(BaseModel):
    text: str


class Upload(OrgAggregate):
    TOPIC = "termstest.Upload"

    class Created(OrgAggregate.Created):
        TOPIC = "termstest.Upload.Created"
        text: str

    @event(Created)
    def __init__(self, text: str) -> None:
        self.text = text


termstest = Module(
    namespace="termstest",
    version="1.0.0",
    publisher="platform",
    permissions={"termstest:read": {"org": "member"}, "termstest:write": {"org": "member"}},
)
termstest.aggregate(Upload, read_permission="termstest:read")
post = CommandRef[Post]("termstest.Upload.create", creates=True)


@termstest.command(post, aggregate=Upload, permission="termstest:write")
def create_upload(ctx: CommandCtx, payload: Post) -> Upload:
    ctx.require_agreement("uploaded_images")
    return Upload(text=payload.text)


@pytest.fixture
def first_party_modules():
    return [tgzr.orgs.modules.directory.server.module, tgzr.orgs.modules.tasks.server.module, termstest]


@pytest.fixture
def bob(org, issuer) -> Principal:
    org.seed_access()
    p = org.authenticator.authenticate(member_token(org, issuer, "bob", "member"))
    org.catch_up()
    return p


def q(org, principal, name, params=None):
    return org.queries.run(principal, "terms", name, params or {})


def cmd(org, principal, agg, name, payload):
    return org.commands.execute(principal, agg, name, payload)


def test_builtin_uploaded_images_exists_without_events(org, bob):
    rows = q(org, bob, "list")
    assert [r.name for r in rows] == ["uploaded_images"]
    row = rows[0]
    assert row.builtin and row.version == 1 and row.title == "Uploaded Images" and "I agree" in row.text
    st = q(org, bob, "status", {"name": "uploaded_images"})
    assert (st.version, st.agreed_version, st.agreed) == (1, None, False)


def test_require_agreement_refuses_then_accepts(org, bob):
    with pytest.raises(CommandRejected) as err:
        cmd(org, bob, "termstest.Upload", "create", {"text": "x"})
    assert err.value.reason == "agreement_required" and "uploaded_images" in str(err.value)
    cmd(org, bob, "terms.Agreement", "agree", {"name": "uploaded_images", "version": 1})
    cmd(org, bob, "termstest.Upload", "create", {"text": "x"})
    org.catch_up()
    st = q(org, bob, "status", {"name": "uploaded_images"})
    assert (st.agreed_version, st.agreed) == (1, True)


def test_services_are_never_asked(org):
    cmd(org, ADMIN, "termstest.Upload", "create", {"text": "x"})


def test_a_new_text_raises_the_version_and_asks_again(org, bob):
    cmd(org, bob, "terms.Agreement", "agree", {"name": "uploaded_images", "version": 1})
    cmd(org, ADMIN, "terms.Terms", "edit", {"name": "uploaded_images", "title": "Images", "text": "New rules."})
    org.catch_up()
    assert q(org, bob, "get", {"name": "uploaded_images"}).version == 2
    with pytest.raises(CommandRejected, match="version 2"):
        cmd(org, bob, "termstest.Upload", "create", {"text": "x"})
    with pytest.raises(CommandRejected, match="read them again"):
        cmd(org, bob, "terms.Agreement", "agree", {"name": "uploaded_images", "version": 1})
    # a title-only edit keeps the version
    cmd(org, ADMIN, "terms.Terms", "edit", {"name": "uploaded_images", "title": "Pictures", "text": "New rules."})
    org.catch_up()
    row = q(org, bob, "get", {"name": "uploaded_images"})
    assert (row.title, row.version) == ("Pictures", 2)


def test_admins_create_and_retire_terms(org, bob):
    cmd(org, ADMIN, "terms.Terms", "create", {"name": "shared_files", "title": "Shared files", "text": "Be nice."})
    with pytest.raises(CommandRejected, match="exist already"):
        cmd(org, ADMIN, "terms.Terms", "create", {"name": "shared_files", "title": "x", "text": "y"})
    with pytest.raises(CommandRejected, match="built-in"):
        cmd(org, ADMIN, "terms.Terms", "retire", {"name": "uploaded_images"})
    cmd(org, ADMIN, "terms.Terms", "retire", {"name": "shared_files"})
    org.catch_up()
    rows = q(org, bob, "list")
    assert [(r.name, r.retired) for r in rows] == [("uploaded_images", False), ("shared_files", True)]
    assert q(org, bob, "status", {"name": "shared_files"}).agreed  # retired: nothing to agree to


def test_members_cannot_manage_terms(org, bob):
    from tgzr.orgs.org.auth import Forbidden

    with pytest.raises(Forbidden):
        cmd(org, bob, "terms.Terms", "create", {"name": "x", "title": "x", "text": "y"})


def test_agreements_are_readable_by_their_member_only(org, bob):
    from tgzr.orgs.eventstore import EventFilter

    cmd(org, bob, "terms.Agreement", "agree", {"name": "uploaded_images", "version": 1})
    evs = org.store.read(after=0, limit=100, filter=EventFilter.of(event_types=["terms.Agreement.Agreed"]))
    bob_id = org.member_book.by_identity(ISSUER, "bob").id
    assert [e.access_object for e in evs] == [f"user:{bob_id}"]

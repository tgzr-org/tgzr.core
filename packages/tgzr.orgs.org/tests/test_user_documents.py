"""D62: the built-in user_documents module. A member's documents, identified
by (member, app, name), with revisions, deletion and erasure."""

from __future__ import annotations

import pytest
from org_conftest import add_service, bearer, make_org_settings, member_token, post_path, service_token
from tgzr.orgs.org.builtin.user_documents import document_id

AGG = "user_documents.Document"
CREATE = f"/aggregates/{AGG}/commands/create"
LIST = "/queries/user_documents/list"
GET = "/queries/user_documents/get"


class Caller:
    """One member's calls, each query reading its own writes."""

    def __init__(self, client, token: str):
        self.client = client
        self.headers = bearer(token)
        self.position = 0

    def _command(self, path: str, body: dict):
        r = post_path(self.client, path, json=body, headers=self.headers)
        if r.status_code in (200, 201):
            self.position = r.json()["position"]
        return r

    def create(self, app: str, name: str, content: dict):
        return self._command(CREATE, {"app": app, "name": name, "content": content})

    def replace(self, doc_id: str, base_revision: int, content: dict):
        return self._command(
            f"/aggregates/{AGG}/{doc_id}/commands/replace", {"base_revision": base_revision, "content": content}
        )

    def delete(self, doc_id: str, base_revision: int):
        return self._command(f"/aggregates/{AGG}/{doc_id}/commands/delete", {"base_revision": base_revision})

    def list(self, **params):
        r = self.client.get(LIST, params={"min_position": self.position, **params}, headers=self.headers)
        assert r.status_code == 200, r.text
        return r.json()

    def heads(self, **params) -> dict[tuple[str, str], tuple[int, bool]]:
        return {(d["app"], d["name"]): (d["revision"], d["deleted"]) for d in self.list(**params)}

    def get(self, doc_id: str):
        return self.client.get(GET, params={"id": doc_id, "min_position": self.position}, headers=self.headers)


@pytest.fixture
def alice(client, issuer):
    return Caller(client, issuer.token())


@pytest.fixture
def bob(client, org, issuer):
    # 'reader' holds no user_documents permission: the module is open to any member.
    return Caller(client, member_token(org, issuer, "bob", "reader"))


def test_create_list_and_get(alice, org):
    r = alice.create("notes", "prefs", {"sort": "date"})
    assert r.status_code == 200, r.text
    doc_id = r.json()["aggregate_id"]
    member = org.member_book.by_identity("https://issuer.test", "alice")
    assert doc_id == str(document_id(member.id, "notes", "prefs"))

    (head,) = alice.list()
    assert {k: head[k] for k in ("id", "app", "name", "revision", "deleted")} == {
        "id": doc_id,
        "app": "notes",
        "name": "prefs",
        "revision": 1,
        "deleted": False,
    }
    assert "content" not in head
    body = alice.get(doc_id).json()
    assert body["content"] == {"sort": "date"} and body["revision"] == 1


def test_several_documents_per_app(alice):
    assert alice.create("notes", "prefs", {"a": 1}).status_code == 200
    assert alice.create("notes", "layout", {"b": 2}).status_code == 200
    assert alice.create("manage", "theme", {"c": 3}).status_code == 200
    assert alice.heads() == {
        ("manage", "theme"): (1, False),
        ("notes", "layout"): (1, False),
        ("notes", "prefs"): (1, False),
    }
    assert set(alice.heads(app="notes")) == {("notes", "layout"), ("notes", "prefs")}


def test_creating_the_same_document_twice_conflicts(alice):
    assert alice.create("notes", "prefs", {"a": 1}).status_code == 200
    assert alice.create("notes", "prefs", {"a": 2}).status_code == 409
    assert alice.heads() == {("notes", "prefs"): (1, False)}


def test_replace_needs_the_current_revision(alice):
    doc_id = alice.create("notes", "prefs", {"v": 1}).json()["aggregate_id"]
    assert alice.replace(doc_id, 1, {"v": 2}).status_code == 200
    stale = alice.replace(doc_id, 1, {"v": 3})
    assert stale.status_code == 400
    assert stale.json()["detail"] == "stale revision: the document is at revision 2, this change is based on 1"
    body = alice.get(doc_id).json()
    assert body["content"] == {"v": 2} and body["revision"] == 2
    # An identical content is still a revision: the caller can count on base + 1.
    assert alice.replace(doc_id, 2, {"v": 2}).status_code == 200
    assert alice.heads() == {("notes", "prefs"): (3, False)}


def test_delete_then_replace_brings_the_document_back(alice):
    doc_id = alice.create("notes", "prefs", {"v": 1}).json()["aggregate_id"]
    assert alice.delete(doc_id, 2).status_code == 400  # stale
    assert alice.delete(doc_id, 1).status_code == 200
    assert alice.heads() == {("notes", "prefs"): (2, True)}
    body = alice.get(doc_id).json()
    assert body["deleted"] is True and body["content"] is None
    # Deleting again changes nothing.
    assert alice.delete(doc_id, 2).status_code == 200
    assert alice.heads() == {("notes", "prefs"): (2, True)}
    # The name is taken by the deleted document: replace, not create.
    assert alice.create("notes", "prefs", {"v": 9}).status_code == 409
    assert alice.replace(doc_id, 2, {"v": 3}).status_code == 200
    body = alice.get(doc_id).json()
    assert body["deleted"] is False and body["content"] == {"v": 3} and body["revision"] == 3


def test_documents_are_private_to_their_member(alice, bob):
    doc_id = alice.create("notes", "prefs", {"mine": True}).json()["aggregate_id"]
    bob.position = alice.position
    assert bob.list() == []
    assert bob.get(doc_id).status_code == 404
    assert bob.replace(doc_id, 1, {"mine": False}).status_code == 404
    assert bob.delete(doc_id, 1).status_code == 404
    # The same app and name is another document for another member.
    r = bob.create("notes", "prefs", {"bob": True})
    assert r.status_code == 200 and r.json()["aggregate_id"] != doc_id
    assert alice.get(doc_id).json()["content"] == {"mine": True}


def test_members_read_only_their_own_documents_events(client, alice, bob, issuer):
    alice.create("notes", "prefs", {"secret": 1})
    bob.create("notes", "prefs", {"mine": 1})
    params = {"stream_types": "user_documents.Document"}
    bobs = client.get("/events", params=params, headers=bob.headers).json()
    assert [e["data"]["content"] for e in bobs] == [{"mine": 1}]  # access object user:<bob>, not alice's


def test_names_and_size_are_checked(client, org, issuer, tmp_path, config):
    alice = Caller(client, issuer.token())
    assert alice.create("Notes", "prefs", {}).status_code == 422
    assert alice.create("notes", "my prefs", {}).status_code == 422
    assert alice.create("notes", "prefs", {"x": "y" * 70_000}).status_code == 400
    doc_id = alice.create("notes", "prefs", {}).json()["aggregate_id"]
    r = alice.replace(doc_id, 1, {"x": "y" * 70_000})
    assert r.status_code == 400 and "more than the 65536 allowed" in r.json()["detail"]


def test_the_size_limit_is_a_setting(config, tmp_path):
    assert make_org_settings(config, tmp_path, user_document_max_bytes=10).user_document_max_bytes == 10


def test_services_have_no_documents(client, org):
    sid = add_service(org, "bot", "member")  # a member service: still no documents
    h = bearer(service_token(org, sid))
    r = post_path(client, CREATE, json={"app": "notes", "name": "prefs", "content": {}}, headers=h)
    assert r.status_code == 400
    assert r.json()["detail"] == "user documents belong to org members, and this caller is not one"
    assert client.get(LIST, headers=h).status_code == 400


def test_the_content_is_erased_with_the_member(client, org, issuer, bob):
    doc_id = bob.create("notes", "prefs", {"private": "data"}).json()["aggregate_id"]
    member = org.member_book.by_identity("https://issuer.test", "bob")
    # Encrypted in the log.
    stored = [e for e in org.store.read(after=0, limit=1000) if e.stream_id == doc_id]
    assert stored[0].data["content"] == {"private": "data"} and stored[0].data["owner"] == member.id
    result = org.erase_subject(member.id)
    assert "user_documents.documents" in result["rebuilt"]
    body = bob.get(doc_id).json()
    assert body["content"] is None and body["revision"] == 1
    # No new content for an erased member.
    assert bob.replace(doc_id, 1, {"again": 1}).status_code == 409

"""Personal data: crypto-shredding (event-store.md "Personal data", D28, D29)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

import pytest
from es_db import Db
from es_domain import UPCASTER_SAW, Member, Person, PersonNames, ctx, person_names
from sqlalchemy import insert, select
from tgzr.orgs.eventstore import (
    AppendBatch,
    EventStore,
    EventStoreError,
    NewEvent,
    SqlKeyStore,
    StreamAppend,
    SubjectErased,
    generate_master_key,
)
from tgzr.orgs.eventstore.crypto import MARKER, encrypt_value, is_marker
from tgzr.orgs.eventstore.schema import events, subject_keys

SECRET = "Alice Secretname-7f3a"


def _raw_rows(store: EventStore) -> list[dict[str, object]]:
    with store.engine.connect() as conn:
        return [dict(r.data) for r in conn.execute(select(events.c.data).order_by(events.c.position)).all()]


def test_personal_fields_are_encrypted_at_rest_and_decrypted_on_read(db: Db) -> None:
    store = db.store()
    person = Person(name=SECRET, email="alice@example.test")
    store.append_aggregates(person, context=ctx())
    (raw,) = _raw_rows(store)
    assert is_marker(raw["name"]) and is_marker(raw["email"])
    assert raw["name"]["s"] == person.id  # type: ignore[index]  # default subject: the stream id
    assert SECRET not in json.dumps(raw) and "alice@example.test" not in json.dumps(raw)
    ev = store.read()[0]
    assert ev.data == {"name": SECRET, "email": "alice@example.test"}
    loaded = store.load(Person, person.id)
    assert loaded.name == SECRET and loaded.email == "alice@example.test"
    # None is not encrypted (nothing to protect).
    other = Person(name="Bob")
    store.append_aggregates(other, context=ctx())
    assert _raw_rows(store)[1]["email"] is None


def test_keys_are_wrapped_and_one_per_subject(db: Db) -> None:
    store = db.store()
    a = Person(name=SECRET)
    a.rename(name="Alice 2")
    store.append_aggregates(a, Person(name="Bob"), context=ctx())
    with store.engine.connect() as conn:
        rows = conn.execute(select(subject_keys)).all()
    assert len(rows) == 2
    assert store.keystore is not None
    key = store.keystore.get(a.id)
    assert key is not None and len(key) == 32
    assert all(bytes(r.wrapped_key) != key for r in rows)
    assert store.keystore.get("never-seen") is None
    many = store.keystore.get_many([a.id, "never-seen"])
    assert many[a.id] == key and many["never-seen"] is None


def test_erasure(db: Db) -> None:
    store = db.store()
    alice, bob = Person(name=SECRET), Person(name="Bob")
    store.append_aggregates(alice, bob, context=ctx())
    ks = store.keystore
    assert ks is not None
    assert ks.erase(alice.id) is True
    assert ks.is_erased(alice.id) and not ks.is_erased(bob.id)
    assert ks.erase(alice.id) is False  # idempotent
    by_stream = {e.stream_id: e.data for e in store.read()}
    assert by_stream[alice.id] == {"name": None, "email": None}
    assert by_stream[bob.id]["name"] == "Bob"
    loaded = store.load(Person, alice.id)
    assert loaded.name is None and loaded.version == 1
    # The ciphertext is still in the log, but no key can open it.
    assert is_marker(_raw_rows(store)[0]["name"])
    # New personal data for an erased subject is refused, and nothing is appended.
    loaded.rename(name="back again")
    with pytest.raises(SubjectErased, match="erased"):
        store.append_aggregates(loaded, context=ctx())
    assert store.max_position() == 2


def test_erasure_by_another_process_applies_at_once(db: Db) -> None:
    store = db.store()
    alice = Person(name=SECRET)
    store.append_aggregates(alice, context=ctx())
    assert store.read()[0].data["name"] == SECRET
    other = SqlKeyStore(db.engine(), db.master_key)  # another process, same master key
    other.erase(alice.id)
    assert store.read()[0].data["name"] is None  # no key cache across batches


def test_projection_holding_personal_data_is_rebuilt_after_erasure(db: Db) -> None:
    store = db.store()
    proj = PersonNames()
    assert proj.holds_personal_data
    sched = db.scheduler(store, [proj])
    alice, bob = Person(name=SECRET), Person(name="Bob")
    store.append_aggregates(alice, bob, context=ctx())
    sched.run_until_idle()

    def names() -> dict[str, str | None]:
        with store.engine.connect() as conn:
            return {str(r.person_id): r.name for r in conn.execute(select(person_names)).all()}

    assert names() == {alice.id: SECRET, bob.id: "Bob"}
    assert store.keystore is not None
    store.keystore.erase(alice.id)
    # D29 step 2: rebuild every projection marked holds_personal_data.
    for name in sched.names:
        f = sched.get(name)
        if getattr(f, "holds_personal_data", False):
            sched.rebuild(name)
    assert names() == {alice.id: None, bob.id: "Bob"}


def test_data_subject_field(db: Db) -> None:
    """DATA_SUBJECT names the field holding the subject (not the stream id)."""
    from tgzr.orgs.eventstore import DomainEvent

    class Mentioned(DomainEvent):
        TOPIC = "estest.Board.Mentioned"
        PERSONAL_FIELDS = ("who_name",)
        DATA_SUBJECT = "who"
        who: str
        who_name: str

    store = db.store()
    batch = AppendBatch(
        (StreamAppend("estest.Board", "b1", 0, (NewEvent(Mentioned, {"who": "p-9", "who_name": SECRET}),)),),
        ctx(),
    )
    store.append(batch)
    assert _raw_rows(store)[0]["who_name"]["s"] == "p-9"  # type: ignore[index]
    assert store.keystore is not None
    store.keystore.erase("p-9")
    assert store.read()[0].data == {"who": "p-9", "who_name": None}
    with pytest.raises(ValueError, match="DATA_SUBJECT field 'who' is empty"):
        store.append(
            AppendBatch(
                (StreamAppend("estest.Board", "b2", 0, (NewEvent(Mentioned, {"who": None, "who_name": "x"}),)),),
                ctx(),
            )
        )


def test_personal_fields_need_a_keystore(db: Db) -> None:
    store = db.store(keystore=False)
    with pytest.raises(EventStoreError, match="needs a key store"):
        store.append_aggregates(Person(name=SECRET), context=ctx())
    assert store.max_position() == 0


def test_bad_master_key() -> None:
    with pytest.raises(ValueError, match="32 bytes"):
        SqlKeyStore(None, "c2hvcnQ=")  # type: ignore[arg-type]
    assert len(generate_master_key()) == 44


def test_an_upcaster_cannot_read_personal_values(db: Db) -> None:
    """A v1 event with a personal field ``mail``: the v1->v2 upcaster moves it to
    ``email`` and only ever sees the encrypted marker."""
    store = db.store()
    member_id = str(uuid.uuid4())
    assert store.keystore is not None
    key = store.keystore.get_or_create(member_id)
    marker = encrypt_value(key, member_id, "member@example.test")
    with store.engine.begin() as conn:
        conn.execute(
            insert(events).values(
                event_id=str(uuid.uuid4()),
                stream_type=Member.TOPIC,
                stream_id=member_id,
                stream_version=1,
                event_type=Member.Joined.TOPIC,
                schema_version=1,
                occurred_at=datetime.now(UTC),
                actor="a|b",
                app="",
                module="estest",
                access_object="org:self",
                data={"mail": marker},
                metadata={},
            )
        )
    UPCASTER_SAW.clear()
    ev = store.read()[0]
    assert ev.data == {"email": "member@example.test"} and ev.schema_version == 2
    assert len(UPCASTER_SAW) == 1
    seen = UPCASTER_SAW[0]
    assert isinstance(seen, dict) and seen[MARKER] == 1  # the marker, never the value
    assert "member@example.test" not in json.dumps(seen)
    assert store.load(Member, member_id).email == "member@example.test"

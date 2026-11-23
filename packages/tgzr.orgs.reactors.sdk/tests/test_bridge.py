"""The test bridge (cross-org.md "Bridge building blocks", M7 acceptance):
two-way mirroring without echo loops, idempotent replays, the personal data
rule and erasure forwarding. Two in-memory orgs stand in for the real ones."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from tgzr.orgs.contract import StoredEvent
from tgzr.orgs.reactors.sdk import Bridge, BridgeSettings, BridgeSide, Mirror, MirrorRule, PersonalDataRefused

BRIDGE_ACTOR = "https://issuer.test|bridge"


class MemOrg:
    """An org's log; ``command`` appends one event per command, keyed for idempotency."""

    def __init__(self, url: str, events_of: dict[str, str]) -> None:
        self.url = url
        self.log: list[StoredEvent] = []
        self.events_of = events_of  # command name -> event type
        self.keys: dict[str, Any] = {}
        self.erased: list[str] = []

    def append(self, event_type: str, data: dict, actor: str) -> StoredEvent:
        ev = StoredEvent(
            position=len(self.log) + 1,
            event_id=str(uuid.uuid4()),
            stream_type=event_type.rpartition(".")[0],
            stream_id=str(uuid.uuid4()),
            stream_version=1,
            event_type=event_type,
            schema_version=1,
            occurred_at=datetime.now(UTC),
            actor=actor,
            module=event_type.split(".")[0],
            data=data,
        )
        self.log.append(ev)
        return ev

    def session(self, actor: str) -> SimpleNamespace:
        def command(name: str, payload: Any, *, aggregate_id=None, idempotency_key=None):
            if idempotency_key in self.keys:
                return self.keys[idempotency_key]
            ev = self.append(self.events_of[name], dict(payload), actor)
            result = SimpleNamespace(events=[ev.event_id], replayed=False)
            self.keys[idempotency_key] = result
            return result

        return SimpleNamespace(command=command)


def run(bridge: Bridge, orgs: dict[str, MemOrg], seen: dict[str, int]) -> int:
    """Feed every new event of both orgs to the bridge until nothing moves; returns rounds."""
    rounds = 0
    while True:
        moved = False
        for name, org in orgs.items():
            while seen[name] < len(org.log):
                ev = org.log[seen[name]]
                seen[name] += 1
                bridge.handle(name, ev)
                moved = True
        rounds += 1
        if not moved or rounds > 20:
            return rounds


@pytest.fixture
def setup():
    a = MemOrg("https://a.example", {"notes.Note.add": "notes.Note.Added"})
    p = MemOrg(
        "https://p.example", {"notes.Note.add": "notes.Note.Added", "people.Person.copy": "people.Person.Copied"}
    )
    rules = [
        # Notes go both ways: each org keeps its own copy.
        MirrorRule("notes a->p", "a", frozenset({"notes.Note.Added"}), lambda ev: Mirror("notes.Note.add", ev.data)),
        MirrorRule("notes p->a", "p", frozenset({"notes.Note.Added"}), lambda ev: Mirror("notes.Note.add", ev.data)),
    ]

    def make(extra_rules=(), personal=lambda _t: (), copied_file=None):
        bridge = Bridge(
            "test-bridge",
            BridgeSide("a", a.url, BRIDGE_ACTOR, a.session(BRIDGE_ACTOR), erase=a.erased.append),
            BridgeSide("p", p.url, BRIDGE_ACTOR, p.session(BRIDGE_ACTOR), erase=p.erased.append),
            [*rules, *extra_rules],
            personal_fields=personal,
            copied_file=copied_file,
        )
        return bridge

    return a, p, make


def test_two_way_mirroring_without_echo_loops(setup):
    a, p, make = setup
    bridge = make()
    seen = {"a": 0, "p": 0}
    a.append("notes.Note.Added", {"text": "from A"}, "https://issuer.test|alice")
    p.append("notes.Note.Added", {"text": "from P"}, "https://issuer.test|paul")
    rounds = run(bridge, {"a": a, "p": p}, seen)
    assert rounds < 5
    assert sorted(e.data["text"] for e in a.log) == ["from A", "from P"]
    assert sorted(e.data["text"] for e in p.log) == ["from A", "from P"]
    # The mirrored event carries where it came from.
    mirrored = next(e for e in p.log if e.data["text"] == "from A")
    origin = bridge.origin_of("p", mirrored.event_id)
    assert origin is not None and origin.startswith("https://a.example/streams/notes.Note/")
    assert origin.endswith("#" + a.log[0].event_id)


def test_a_replayed_source_event_mirrors_once(setup):
    a, p, make = setup
    bridge = make()
    ev = a.append("notes.Note.Added", {"text": "once"}, "https://issuer.test|alice")
    bridge.handle("a", ev)
    bridge.handle("a", ev)  # a crash before the checkpoint: the same event again
    assert [e.data["text"] for e in p.log] == ["once"]


def test_personal_fields_need_a_declaration_and_erasures_are_forwarded(setup):
    a, p, make = setup
    copy_plain = MirrorRule(
        "people",
        "a",
        frozenset({"people.Person.Registered"}),
        lambda ev: Mirror("people.Person.copy", {"email": ev.data["email"]}, subject_id=ev.data["person_id"]),
    )
    personal = {"people.Person.Registered": {"email"}}
    bridge = make([copy_plain], lambda t: personal.get(t, ()))
    ev = a.append("people.Person.Registered", {"person_id": "x1", "email": "x@a.example"}, "https://issuer.test|hr")
    with pytest.raises(PersonalDataRefused, match="email"):
        bridge.handle("a", ev)
    declared = MirrorRule(
        "people",
        "a",
        frozenset({"people.Person.Registered"}),
        lambda ev: Mirror("people.Person.copy", {"email": ev.data["email"]}, subject_id=ev.data["person_id"]),
        personal=frozenset({"email"}),
    )
    bridge = make([declared], lambda t: personal.get(t, ()))
    bridge.handle("a", ev)
    assert [e.data for e in p.log] == [{"email": "x@a.example"}]
    # A erases the person: the bridge erases the copy in P (and only copies it made).
    bridge.handle("a", a.append("org.Subject.Erased", {"subject_id": "x1"}, "org|erasure"))
    bridge.handle("a", a.append("org.Subject.Erased", {"subject_id": "never-copied"}, "org|erasure"))
    assert p.erased == ["x1"]
    assert a.erased == []


def test_two_org_configuration(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for side, url in (("A", "https://a.example"), ("B", "https://b.example")):
        monkeypatch.setenv(f"TGZR_BRIDGE_{side}_ORG_URL", url)
        monkeypatch.setenv(f"TGZR_BRIDGE_{side}_CLIENT_ID", f"bridge-{side}")
        monkeypatch.setenv(f"TGZR_BRIDGE_{side}_CLIENT_SECRET", "s")
    settings = BridgeSettings.from_env(env_file=None)
    assert (settings.a.org_url, settings.b.org_url) == ("https://a.example", "https://b.example")
    assert settings.a.client_id == "bridge-A" and settings.b.client_id == "bridge-B"
    ca, cb = settings.checkpoints()
    assert ca.path != cb.path
    ca.save(5)
    assert cb.position != 5


def test_a_restarted_bridge_still_forwards_erasures_and_checks_nested_personal_values(setup, tmp_path):
    a, p, make = setup
    personal = {"people.Person.Registered": {"contact"}}
    rule = MirrorRule(
        "people",
        "a",
        frozenset({"people.Person.Registered"}),
        lambda ev: Mirror(
            "people.Person.copy", {"email": ev.data["contact"]["email"]}, subject_id=ev.data["person_id"]
        ),
        personal=frozenset({"contact"}),
    )
    state = tmp_path / "bridge-copied.json"
    bridge = make([rule], lambda t: personal.get(t, ()), copied_file=state)
    data = {"person_id": "x2", "contact": {"email": "y@a.example"}}
    bridge.handle("a", a.append("people.Person.Registered", data, "https://issuer.test|hr"))
    # the process restarts: a new Bridge reads what the old one copied
    restarted = make([rule], lambda t: personal.get(t, ()), copied_file=state)
    restarted.handle("a", a.append("org.Subject.Erased", {"subject_id": "x2"}, "org|erasure"))
    assert p.erased == ["x2"]
    # a nested personal value copied by a rule that did not declare it is refused
    undeclared = MirrorRule(
        "people-undeclared",
        "a",
        frozenset({"people.Person.Registered"}),
        lambda ev: Mirror("people.Person.copy", {"email": ev.data["contact"]["email"]}),
    )
    strict = make([undeclared], lambda t: personal.get(t, ()))
    with pytest.raises(PersonalDataRefused, match="contact"):
        strict.handle("a", a.append("people.Person.Registered", data, "https://issuer.test|hr"))

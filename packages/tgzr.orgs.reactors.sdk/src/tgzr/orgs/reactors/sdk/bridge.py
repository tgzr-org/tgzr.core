"""Bridge building blocks (cross-org.md "Bridge building blocks", V3-D25).

A bridge mirrors some events of org A as commands in org B (and back), when
each side must keep its own copy (contracts, separate archives). The actual
bridges are written by hand; these are the parts every one of them needs:

- **Two-org configuration:** :class:`BridgeSettings`, two client-credential
  sets and two checkpoints (``TGZR_BRIDGE_A_*`` and ``TGZR_BRIDGE_B_*``).
- **CloudEvents conversion:** :func:`bridged_from` names a source event by its
  CloudEvents ``source`` and ``id`` (:func:`tgzr.orgs.contract.to_cloudevent`).
- **Echo-loop prevention:** a mirrored command carries
  ``bridged_from = <source>#<id>`` (kept by the bridge with the ids of the events
  the command produced), and the bridge ignores events it produced itself and
  events written with its own identity on that side. So A -> B -> A never loops.
  (The command envelope has no metadata field yet: the bridge keeps the mark.)
- **Automatic idempotency keys** from the source event id: a replayed source
  event never mirrors twice.
- **Personal data rule:** a rule refuses to copy a value of a field the source
  event's schema marks ``x-tgzr-personal`` unless the rule declares that field
  (``personal=``). A rule declaring personal fields **forwards erasures**: when
  the source org records ``org.Subject.Erased`` for a subject it copied, the
  bridge erases it on the target (:attr:`BridgeSide.erase`). The subjects it
  copied are kept in ``copied_file`` so a restart forgets none; the bridge's
  service needs ``org:subjects:read`` on the source org to see erasures. The
  check compares values (nested ones too): a copy the rule transforms (for
  example upper-cased) is not detected, so declare what a rule derives from
  personal fields.

:class:`Bridge` is transport-free: feed it each side's events (from a
:class:`~tgzr.orgs.reactors.sdk.Reactor`, an SSE reader, or a test) with
:meth:`Bridge.handle`.
"""

from __future__ import annotations

import json
import os
import threading
from collections import OrderedDict, deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel
from pydantic_settings import SettingsConfigDict
from tgzr.orgs.contract import StoredEvent, to_cloudevent
from tgzr.orgs.reactors.sdk.checkpoint import Checkpoint
from tgzr.orgs.reactors.sdk.settings import ReactorSettings

__all__ = [
    "ERASED_EVENT",
    "Bridge",
    "BridgeSettings",
    "BridgeSide",
    "Mirror",
    "MirrorRule",
    "PersonalDataRefused",
    "bridged_from",
    "bridge_idempotency_key",
]

ERASED_EVENT = "org.Subject.Erased"


class PersonalDataRefused(Exception):
    """A rule would copy a personal field it did not declare."""


class CommandSender(Protocol):
    def command(
        self, name: str, payload: Any, *, aggregate_id: str | None = ..., idempotency_key: str | None = ...
    ) -> Any: ...


def bridged_from(ev: StoredEvent, org_url: str) -> str:
    """``<CloudEvents source>#<id>``: names the source event in every org."""
    ce = to_cloudevent(ev, org_url)
    return f"{ce['source']}#{ce['id']}"


def bridge_idempotency_key(bridge: str, ev: StoredEvent, index: int) -> str:
    """The key of the ``index``-th command mirrored from ``ev``: the same on every replay."""
    return f"bridge:{bridge}:{ev.event_id}:{index}"


@dataclass
class BridgeSide:
    """One org of the bridge.

    ``actor``: the bridge's own actor there (``<issuer>|<client subject>``): events
    it wrote are never mirrored back. ``session``: anything with ``command(name,
    payload, aggregate_id=, idempotency_key=)`` returning a result with ``events``
    (an :class:`~tgzr.orgs.connect.OrgSession`). ``erase(subject_id)``: erases a
    data subject in this org (``POST /subjects/{id}/erase``)."""

    name: str
    url: str
    actor: str
    session: Any
    erase: Callable[[str], Any] | None = None
    checkpoint: Checkpoint | None = None


@dataclass(frozen=True)
class Mirror:
    """A command to run on the other side. ``subject_id``: the data subject whose
    personal data it copies (for erasure forwarding)."""

    command: str
    payload: Mapping[str, Any]
    aggregate_id: str | None = None
    subject_id: str | None = None


@dataclass(frozen=True)
class MirrorRule:
    name: str
    source: str  # the side's name
    event_types: frozenset[str]
    map: Callable[[StoredEvent], Mirror | Iterable[Mirror] | None]
    personal: frozenset[str] = frozenset()  # personal fields this rule may copy

    @property
    def forwards_erasures(self) -> bool:
        return bool(self.personal)


@dataclass
class _Outcome:
    rule: str
    command: str
    result: Any
    bridged_from: str


class Bridge:
    """Mirrors events between two orgs with the rules.

    ``personal_fields(event_type) -> field names``: the source event's
    ``x-tgzr-personal`` fields (from ``GET /schemas/<type>/v<n>``)."""

    def __init__(
        self,
        name: str,
        a: BridgeSide,
        b: BridgeSide,
        rules: Iterable[MirrorRule],
        *,
        personal_fields: Callable[[str], Iterable[str]],
        copied_file: Path | None = None,
        remember: int = 10_000,
    ) -> None:
        self.name = name
        self.sides = {a.name: a, b.name: b}
        if len(self.sides) != 2:
            raise ValueError("the two sides need different names")
        self.rules = list(rules)
        for rule in self.rules:
            if rule.source not in self.sides:
                raise ValueError(f"rule {rule.name}: unknown side {rule.source!r}")
        self.personal_fields = personal_fields
        self._produced: dict[str, OrderedDict[str, str]] = {n: OrderedDict() for n in self.sides}
        self._remember = remember
        self.copied_file = copied_file
        self._copied: dict[str, set[str]] = {n: set() for n in self.sides}  # target -> subject ids
        self._load_copied()
        self._lock = threading.Lock()
        self.ignored: deque[str] = deque(maxlen=100)  # event ids ignored as echoes (diagnostics)

    def other(self, side: str) -> BridgeSide:
        return next(s for n, s in self.sides.items() if n != side)

    def is_echo(self, side: str, ev: StoredEvent) -> bool:
        """An event this bridge produced on ``side`` (its own identity, or a known id)."""
        with self._lock:
            return ev.actor == self.sides[side].actor or ev.event_id in self._produced[side]

    def origin_of(self, side: str, event_id: str) -> str | None:
        """The ``bridged_from`` mark of an event the bridge produced on ``side``."""
        with self._lock:
            return self._produced[side].get(event_id)

    def handle(self, side: str, ev: StoredEvent) -> list[_Outcome]:
        """Mirror ``ev`` (read on ``side``) to the other side. Echoes are ignored."""
        if self.is_echo(side, ev):
            self.ignored.append(ev.event_id)
            return []
        source, target = self.sides[side], self.other(side)
        if ev.event_type == ERASED_EVENT:
            self._forward_erasure(target, str(ev.data.get("subject_id") or ""))
            return []
        mark = bridged_from(ev, source.url)
        out: list[_Outcome] = []
        index = 0
        for rule in self.rules:
            if rule.source != side or ev.event_type not in rule.event_types:
                continue
            mapped = rule.map(ev)
            mirrors = [mapped] if isinstance(mapped, Mirror) else list(mapped or [])
            for mirror in mirrors:
                self._check_personal(rule, ev, mirror)
                key = bridge_idempotency_key(self.name, ev, index)
                index += 1
                result = target.session.command(
                    mirror.command, dict(mirror.payload), aggregate_id=mirror.aggregate_id, idempotency_key=key
                )
                events = getattr(result, "events", None) or (result.get("events") if isinstance(result, dict) else [])
                with self._lock:
                    produced = self._produced[target.name]
                    for event_id in events or []:
                        produced[str(event_id)] = mark
                    while len(produced) > self._remember:
                        produced.popitem(last=False)
                    if rule.forwards_erasures and mirror.subject_id:
                        if mirror.subject_id not in self._copied[target.name]:
                            self._copied[target.name].add(mirror.subject_id)
                            self._save_copied()
                out.append(_Outcome(rule.name, mirror.command, result, mark))
        if source.checkpoint is not None:
            source.checkpoint.save(ev.position)
        return out

    def _check_personal(self, rule: MirrorRule, ev: StoredEvent, mirror: Mirror) -> None:
        undeclared = set(self.personal_fields(ev.event_type)) - set(rule.personal)
        values = {repr(v) for v in _leaves(mirror.payload)}
        for name in sorted(undeclared):
            leaves = [v for v in _leaves(ev.data.get(name)) if v is not None and v != ""]
            if any(repr(v) in values for v in leaves):
                raise PersonalDataRefused(
                    f"rule {rule.name} copies the personal field {name!r} of {ev.event_type}: "
                    "declare it (personal=...) to copy it, and its erasures will be forwarded"
                )

    def _forward_erasure(self, target: BridgeSide, subject_id: str) -> None:
        with self._lock:
            copied = subject_id in self._copied[target.name]
        if copied and target.erase is not None:
            target.erase(subject_id)
            with self._lock:  # forgotten only once erased (a failure retries on replay)
                self._copied[target.name].discard(subject_id)
                self._save_copied()

    def _load_copied(self) -> None:
        if self.copied_file is None or not self.copied_file.is_file():
            return
        data = json.loads(self.copied_file.read_text(encoding="utf-8"))
        for name, ids in (data.get("copied") or {}).items():
            if name in self._copied:
                self._copied[name] = set(map(str, ids))

    def _save_copied(self) -> None:
        if self.copied_file is None:
            return
        self.copied_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.copied_file.with_suffix(self.copied_file.suffix + ".tmp")
        body = {"bridge": self.name, "copied": {n: sorted(ids) for n, ids in self._copied.items()}}
        tmp.write_text(json.dumps(body), encoding="utf-8")
        os.replace(tmp, self.copied_file)


def _leaves(value: Any) -> Iterable[Any]:
    if isinstance(value, Mapping):
        for v in value.values():
            yield from _leaves(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _leaves(v)
    else:
        yield value


class BridgeSettings(BaseModel):
    """Two orgs' settings: ``TGZR_BRIDGE_A_ORG_URL``, ``TGZR_BRIDGE_A_CLIENT_ID``,
    ``TGZR_BRIDGE_A_CLIENT_SECRET``, ``TGZR_BRIDGE_A_STATE_FILE``… and the same with ``B``."""

    a: ReactorSettings
    b: ReactorSettings

    @classmethod
    def from_env(cls, env_file: str | None = ".env") -> BridgeSettings:
        def side(letter: str) -> ReactorSettings:
            class S(ReactorSettings):
                model_config = SettingsConfigDict(
                    env_prefix=f"TGZR_BRIDGE_{letter}_", env_file=env_file, extra="ignore"
                )
                state_file: Path = Path(f"bridge-{letter.lower()}-state.json")
                dead_letter_file: Path = Path(f"bridge-{letter.lower()}-dead-letters.json")

            return S()  # type: ignore[call-arg]

        return cls(a=side("A"), b=side("B"))

    def checkpoints(self) -> tuple[Checkpoint, Checkpoint]:
        """One checkpoint per org (each position only means something on its org)."""
        return Checkpoint(self.a.state_file, self.a.org_url), Checkpoint(self.b.state_file, self.b.org_url)

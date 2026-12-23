"""The reactor loop: follow the log (SSE), dispatch each event to its rules,
retry, park, checkpoint.

Write rules as plain functions and register them for event types::

    class Settings(ReactorSettings):
        welcome_title: str = "Welcome {name}"

    reactor: Reactor[Settings] = Reactor("acme.onboarding")

    @reactor.on("directory.Person.Registered", needs=["entities:write"])
    def welcome(ctx: Context[Settings], event: StoredEvent) -> None:
        ctx.command("entities.Entity.create", {"type": "task", "code": ..., "name": ctx.settings.welcome_title.format(name=...)})

**Automatic idempotency keys (V3-D7).** Every ``ctx.command(...)`` carries an
``Idempotency-Key`` derived from (reactor name, rule name, event id, index of
the call within the rule run). When the same event reaches the rule again (a
crash before the checkpoint was saved, a retry after a lost response, a replay
from an older position, a dead letter retried), its commands carry the same
keys and the org replays their first results instead of running them again.
So a rule must send the same commands, in the same order, with the same
payloads, each time it sees the same event (decide from the event and from
queries at the event's position, not from the clock). The org keeps keys for
7 days.

A rule run ends in one of these ways:

* it **returns**: done;
* it raises :class:`Skip`: nothing to do (logged), done;
* it raises :class:`Fatal`, or the org refuses the reactor (401, 403, access
  revoked): the reactor **stops**; a person must fix the configuration;
* the org is **unavailable** (network error, 429, 502-504, a lagging
  projection): retried with backoff **until it works** (an outage must not
  park every event);
* **anything else** (a bug, a command the org rejects): retried with backoff
  up to ``max_attempts`` times, then the event is **parked** for that rule in
  the dead-letter file (:mod:`.dead_letters`) and the reactor moves on.

The checkpoint advances past an event only once every rule is done with it
(returned, skipped or parked).
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Generic, TypeVar, cast, overload

import httpx
from pydantic import BaseModel
from tgzr.orgs.connect import AccessRevoked, LoginError, OrgSession, idempotency_key_for
from tgzr.orgs.contract import (
    CommandRef,
    CommandResult,
    DomainEvent,
    ProblemCode,
    ProblemError,
    QueryRef,
    StoredEvent,
    typed,
)
from tgzr.orgs.reactors.sdk._trace import rule_trace
from tgzr.orgs.reactors.sdk.checkpoint import Checkpoint, CheckpointMismatch
from tgzr.orgs.reactors.sdk.dead_letters import DeadLetter, DeadLetters
from tgzr.orgs.reactors.sdk.settings import MissingCredentials, ReactorSettings

__all__ = ["Context", "Fatal", "Reactor", "Rule", "Runner", "Skip", "grants"]

log = logging.getLogger("tgzr.orgs.reactors.sdk")

S = TypeVar("S", bound=ReactorSettings)
P = TypeVar("P", bound=BaseModel)
R = TypeVar("R")


class Skip(Exception):
    """The event needs nothing from this rule."""


class Fatal(Exception):
    """Stop the reactor: retrying cannot fix this."""


_FATAL_CODES = {ProblemCode.UNAUTHENTICATED, ProblemCode.PERMISSION_DENIED, ProblemCode.MEMBERSHIP_REQUIRED}
_TRANSIENT_CODES = {ProblemCode.PROJECTION_LAGGING, ProblemCode.PROJECTION_REBUILDING, ProblemCode.RATE_LIMITED}
_TRANSIENT_STATUSES = {429, 502, 503, 504}


def _fatal_reason(e: BaseException) -> str | None:
    """Why ``e`` must stop the reactor, or None."""
    if isinstance(e, AccessRevoked):
        return str(e)
    if isinstance(e, LoginError):
        return f"cannot get a token: {e}"
    if isinstance(e, MissingCredentials):
        return str(e)
    if isinstance(e, ProblemError) and (e.code in _FATAL_CODES or e.status in (401, 403)):
        return f"the org refused the reactor ({e.code or e.status}): {e}. Check its client credentials and roles"
    return None


def _transient(e: BaseException) -> bool:
    """The org is unavailable, not the event poisoned: retry without counting attempts."""
    if isinstance(e, httpx.TransportError):
        return True
    return isinstance(e, ProblemError) and (e.code in _TRANSIENT_CODES or e.status in _TRANSIENT_STATUSES)


def grants(granted: Iterable[str], permission: str) -> bool:
    """The org's permission matching: exact, ``*`` or ``<namespace>:*``."""
    return any(g == "*" or g == permission or (g.endswith(":*") and permission.startswith(g[:-1])) for g in granted)


@dataclass
class Context(Generic[S]):
    """What a rule gets besides the event: the session, settings, who it is, and
    :meth:`command` / :meth:`query`. One context per rule run (attempt)."""

    session: OrgSession
    settings: S
    event: StoredEvent
    reactor: str  # the reactor's name
    rule: str  # the rule's name
    actor: str  # this reactor's own actor ("<issuer>|<client subject>"), to recognise its own events
    me: dict[str, Any] = field(
        default_factory=dict[str, Any]
    )  # the org's /me answer: groups, relations and permissions on org:self
    log: logging.Logger = field(default=log)
    calls: int = 0  # commands sent so far in this run

    def idempotency_key(self, index: int) -> str:
        """The key of this rule's ``index``-th command for this event."""
        return idempotency_key_for(self.reactor, self.rule, self.event.event_id, index)

    def command(
        self,
        ref: CommandRef[Any] | str,
        payload: BaseModel | Mapping[str, Any] | None = None,
        *,
        aggregate_id: str | None = None,
        expected_version: int | None = None,
    ) -> CommandResult:
        """Run a command with an automatic idempotency key (``result.replayed`` is
        true when the org had already run it for this event and rule).

        ``ref`` is a module contract's ``CommandRef`` or the envelope's command
        name (``"tasks.Assignment.assign"``)."""
        key = self.idempotency_key(self.calls)
        self.calls += 1
        if isinstance(ref, CommandRef):
            return self.session.command(
                ref,
                payload if payload is not None else {},
                aggregate_id=aggregate_id,
                expected_version=expected_version,
                idempotency_key=key,
            )
        return self.session.command(
            ref, payload, aggregate_id=aggregate_id, expected_version=expected_version, idempotency_key=key
        )

    @overload
    def query(
        self, ref: QueryRef[P, R], params: P | Mapping[str, Any] | None = None, *, min_position: int | None = None
    ) -> R: ...

    @overload
    def query(
        self, ref: str, params: BaseModel | Mapping[str, Any] | None = None, *, min_position: int | None = None
    ) -> Any: ...

    def query(
        self,
        ref: QueryRef[Any, Any] | str,
        params: BaseModel | Mapping[str, Any] | None = None,
        *,
        min_position: int | None = None,
    ) -> Any:
        """Run a query. Pass ``min_position=event.position`` to read at least as of
        the event (the org waits for the projections, or answers
        ``projection_lagging``, which the reactor retries)."""
        if isinstance(ref, QueryRef):
            return self.session.query(ref, params, min_position=min_position)
        return self.session.query(ref, params, min_position=min_position)


Rule = Callable[[Context[Any], StoredEvent], None]


@dataclass(frozen=True)
class _Registration:
    name: str
    fn: Rule
    needs: tuple[str, ...]
    # event type -> the DomainEvent class the rule gets instead of the StoredEvent (V3-D66)
    classes: Mapping[str, type[DomainEvent]] = field(default_factory=dict[str, type[DomainEvent]])


class Reactor(Generic[S]):
    """Rules by event type, and the loop that runs them."""

    def __init__(self, name: str) -> None:
        """``name``: the reactor's stable name, usually its package name. It is part
        of every idempotency key (renaming it makes old events look new) and the
        logger of the loop and of the rules (``ctx.log``)."""
        if not name:
            raise ValueError("Reactor() needs a name (your package name): it is part of the idempotency keys")
        self.name = name
        self.log = logging.getLogger(name)
        self._rules: dict[str, list[_Registration]] = {}
        self._by_name: dict[str, _Registration] = {}

    # -- registration ---------------------------------------------------------------

    def on(
        self, *event_types: str | type[DomainEvent], needs: Iterable[str] = (), name: str | None = None
    ) -> Callable[[Any], Any]:
        """Register a rule for event types.

        An event type is its name (the rule gets the :class:`StoredEvent`) or its event class
        from a module's contract (V3-D66: the rule gets the event read into that class, see
        :func:`tgzr.orgs.contract.typed`, with the stored metadata as ``event.stored``)::

            @reactor.on(ec.MembersAdded, needs=["entity_collections:read"])
            def notify(ctx, event: ec.MembersAdded) -> None: ...

        ``needs``: the permissions the rule uses (to read the events and to call
        commands and queries); ``check`` reports any the service lacks.
        ``name``: the rule's stable name (default: the function's name); it is
        part of the idempotency keys of the rule's commands."""
        if not event_types:
            raise ValueError("on() needs at least one event type")
        names: list[str] = []
        classes: dict[str, type[DomainEvent]] = {}
        for t in event_types:
            if isinstance(t, str):
                names.append(t)
            elif isinstance(t, type) and issubclass(t, DomainEvent) and t.TOPIC:
                names.append(t.TOPIC)
                classes[t.TOPIC] = t
            else:
                raise TypeError(f"on(): {t!r} is neither an event type name nor an event class with a TOPIC")

        def register(fn: Any) -> Any:
            rule_name = name or fn.__name__
            if rule_name in self._by_name:
                raise ValueError(f"{self.name} already has a rule named {rule_name!r}; pass name= to on()")
            reg = _Registration(rule_name, fn, tuple(needs), classes)
            self._by_name[rule_name] = reg
            for t in names:
                self._rules.setdefault(t, []).append(reg)
            return fn

        return register

    @property
    def event_types(self) -> list[str]:
        return sorted(self._rules)

    @property
    def rule_names(self) -> list[str]:
        return sorted(self._by_name)

    def needs(self) -> dict[str, list[str]]:
        """permission -> names of the rules needing it."""
        out: dict[str, list[str]] = {}
        for reg in self._by_name.values():
            for p in reg.needs:
                out.setdefault(p, []).append(reg.name)
        return {p: sorted(names) for p, names in out.items()}

    # -- running --------------------------------------------------------------------

    def runner(
        self,
        settings: S,
        session: OrgSession,
        *,
        stop: threading.Event | None = None,
        dead_letters: DeadLetters | None = None,
    ) -> Runner[S]:
        """Ask the org who we are (fails fast with :class:`Fatal` on bad
        credentials) and return what handles events with ``session``."""
        try:
            me = session.me()
        except httpx.TransportError as e:
            raise Fatal(f"cannot reach the org at {settings.org_url}: {e}") from e
        except Exception as e:
            reason = _fatal_reason(e)
            if reason is not None:
                raise Fatal(reason) from e
            raise
        letters = dead_letters if dead_letters is not None else DeadLetters(settings.dead_letter_file, settings.org_url)
        return Runner(
            reactor=self,
            session=session,
            settings=settings,
            actor=f"{me.get('issuer', '')}|{me.get('subject', '')}",
            me=me,
            dead_letters=letters,
            stop=stop or threading.Event(),
        )

    def session_for(self, settings: S) -> OrgSession:
        """An ``OrgSession`` on ``settings.org_url`` with the reactor's client credentials."""
        try:
            return OrgSession(settings.org_url, settings.token_source())
        except (MissingCredentials, LoginError) as e:
            raise Fatal(str(e)) from e
        except httpx.HTTPError as e:
            raise Fatal(f"cannot read {settings.org_url}/info to find the token endpoint: {e}") from e

    def _heartbeats(self, settings: Any, session: Any, checkpoint: Any, done: threading.Event) -> None:
        _heartbeat_loop(self, settings, session, checkpoint, done)

    def run(
        self,
        settings: S,
        *,
        session: OrgSession | None = None,
        stop: threading.Event | None = None,
        reconnect_delay: float = 0.5,
    ) -> None:
        """Handle events until ``stop`` is set (or forever).

        Without ``session``, one is made from the settings' client credentials
        (:meth:`ReactorSettings.token_source`). Raises :class:`Fatal` when the
        reactor must stop (bad credentials, refused access, a foreign state file)."""
        try:
            checkpoint = Checkpoint(settings.state_file, settings.org_url)
        except CheckpointMismatch as e:
            raise Fatal(str(e)) from e
        try:
            letters = DeadLetters(settings.dead_letter_file, settings.org_url)
        except ValueError as e:
            raise Fatal(str(e)) from e
        stop = stop or threading.Event()
        own = session is None
        session = session or self.session_for(settings)
        try:
            runner = self.runner(settings, session, stop=stop, dead_letters=letters)
            start: dict[str, Any] = {}
            if checkpoint.position is not None:
                start["last_event_id"] = checkpoint.position
            elif settings.start == "beginning":
                start["after"] = 0
            self.log.info(
                "%s: processing %s as %s, from %s",
                self.name,
                ", ".join(self.event_types),
                runner.actor,
                "the head" if not start else f"position {checkpoint.position or 0}",
            )
            if stop.is_set():
                return
            stream = session.stream(
                event_types=self.event_types,  # the org filters: we only receive what rules handle
                on_checkpoint=checkpoint.save,  # past events we may not see, or did not ask for
                reconnect_delay=reconnect_delay,
                **start,
            )
            done = threading.Event()

            def close_on_stop() -> None:
                while not done.is_set():
                    if stop.wait(0.2):
                        stream.close()
                        return

            watcher = threading.Thread(target=close_on_stop, name=f"{self.name}-stop", daemon=True)
            watcher.start()
            if getattr(settings, "name", None):
                beat = threading.Thread(
                    target=self._heartbeats,
                    args=(settings, session, checkpoint, done),
                    name=f"{self.name}-heartbeat",
                    daemon=True,
                )
                beat.start()
            in_flight: StoredEvent | None = None
            try:
                for event in stream:
                    in_flight = event
                    if not runner.handle(event):
                        return  # stopped mid-retry: the event will be handled again next run
                    in_flight = None
                    checkpoint.save(event.position)
            except Exception as e:
                reason = _fatal_reason(e)
                if reason is not None:
                    raise Fatal(f"subscription ended: {reason}") from e
                raise
            finally:
                done.set()
                stream.close()
                if in_flight is not None:
                    # Resume just before the unfinished event (a first run from the head
                    # has no checkpoint yet, and must not skip it next time).
                    checkpoint.save(in_flight.position - 1)
                elif stream.position is not None:
                    checkpoint.save(stream.position)  # the head we started at, or a later checkpoint
        finally:
            if own:
                session.close()


def _heartbeat_loop(reactor: Reactor[Any], settings: Any, session: Any, checkpoint: Any, done: threading.Event) -> None:
    """Every ``heartbeat_seconds``: the declared reactor's position and version (the org
    shows "3 events behind" or "offline since 10:42"). A failed heartbeat is logged, not fatal."""
    while True:
        try:
            session.reactor_heartbeat(settings.name, checkpoint.position or 0, settings.reactor_version)
        except Exception as e:  # noqa: BLE001 - health reporting never stops the reactor
            reactor.log.warning("%s: heartbeat failed: %s", reactor.name, e)
        if done.wait(settings.heartbeat_seconds):
            return


@dataclass
class Runner(Generic[S]):
    """A reactor bound to a session: handles events and dead letters."""

    reactor: Reactor[S]
    session: OrgSession
    settings: S
    actor: str
    me: dict[str, Any]
    dead_letters: DeadLetters
    stop: threading.Event

    def context(self, rule: str, event: StoredEvent) -> Context[S]:
        return Context(
            session=self.session,
            settings=self.settings,
            event=event,
            reactor=self.reactor.name,
            rule=rule,
            actor=self.actor,
            me=self.me,
            log=self.reactor.log,
        )

    def handle(self, event: StoredEvent) -> bool:
        """Run every rule for ``event``. Returns False only if ``stop`` was set
        while retrying (the event is then NOT done and must not be checkpointed)."""
        for reg in self.reactor._rules.get(event.event_type, []):  # pyright: ignore[reportPrivateUsage]
            if not self._run(reg, event):
                return False
        return True

    def _attempt(self, reg: _Registration, event: StoredEvent) -> None:
        ctx = self.context(reg.name, event)
        span = f"reactor {self.reactor.name}.{reg.name}"
        attributes: dict[str, str | int] = {
            "tgzr.reactor": self.reactor.name,
            "tgzr.reactor.rule": reg.name,
            "tgzr.event.type": event.event_type,
            "tgzr.event.position": event.position,
        }
        with rule_trace(event.traceparent, span, attributes):
            cls = reg.classes.get(event.event_type)
            # a rule on an event class gets the typed event (V3-D66)
            reg.fn(ctx, cast(Any, typed(event, cls)) if cls is not None else event)

    def _run(self, reg: _Registration, event: StoredEvent) -> bool:
        s = self.settings
        delay = s.backoff_start
        failures = 0
        where = f"{reg.name} @{event.position} {event.event_type}"
        log_ = self.reactor.log
        while True:
            try:
                self._attempt(reg, event)
                return True
            except Skip as e:
                log_.info("%s: skipped: %s", where, e)
                return True
            except Fatal:
                raise
            except Exception as e:  # noqa: BLE001 - classified below
                reason = _fatal_reason(e)
                if reason is not None:
                    raise Fatal(f"{where}: {reason}") from e
                error = f"{type(e).__name__}: {e}"
                if _transient(e):
                    log_.warning("%s: org unavailable (%s); retrying in %.1f s", where, error, delay)
                else:
                    failures += 1
                    if failures >= max(1, s.max_attempts):
                        self.dead_letters.park(reg.name, event, error, failures)
                        log_.error(
                            "%s: failed %d times (%s); parked in %s", where, failures, error, self.dead_letters.path
                        )
                        return True
                    log_.warning(
                        "%s: %s; attempt %d of %d, retrying in %.1f s", where, error, failures, s.max_attempts, delay
                    )
            if self.stop.wait(delay):
                return False
            delay = min(delay * 2, s.backoff_max)

    def retry(self, letter: DeadLetter) -> bool:
        """Run a parked rule once more (same idempotency keys). On success (or
        :class:`Skip`) the letter is removed; on failure it stays, with the new error."""
        reg = self.reactor._by_name.get(letter.rule)  # pyright: ignore[reportPrivateUsage]
        if reg is None:
            raise ValueError(
                f"{self.reactor.name} has no rule {letter.rule!r} (renamed or removed?); "
                f"drop the dead letter of event {letter.event.event_id} instead"
            )
        try:
            self._attempt(reg, letter.event)
        except Skip:
            pass
        except Fatal:
            raise
        except Exception as e:  # noqa: BLE001
            reason = _fatal_reason(e)
            if reason is not None:
                raise Fatal(reason) from e
            self.dead_letters.park(letter.rule, letter.event, f"{type(e).__name__}: {e}", letter.attempts + 1)
            return False
        self.dead_letters.remove(letter)
        return True

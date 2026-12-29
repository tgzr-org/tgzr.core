"""One holder per name, whatever happens at the same moment (module API 3.2): secrets, reactors,
reactor hosts, and the modules of others."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any

import pytest
from org_conftest import ISSUER, add_service, grant, member_token
from pydantic import BaseModel
from sqlalchemy import Column, MetaData, String, Table, delete, insert, select, update
from tgzr.orgs.contract.events import DomainEvent
from tgzr.orgs.contract.refs import CommandRef
from tgzr.orgs.eventstore import AppendContext, EventFilter
from tgzr.orgs.org.auth import AuthError, system_principal
from tgzr.orgs.org.modules import (
    CommandCtx,
    CommandRejected,
    Module,
    NoPayload,
    OrgAggregate,
    Projection,
    ReactionCtx,
    UniqueValue,
    event,
)
from tgzr.orgs.org.modules.context import OwnershipError

A = system_principal("test")

# -- a module as anyone writes one: shelves have unique names, a request makes one in a reaction ------


class Named(BaseModel):
    name: str


class Asked(BaseModel):
    names: list[str]


class Opened(DomainEvent):
    TOPIC = "shelf.Shelf.Opened"
    name: str


class Renamed(DomainEvent):
    TOPIC = "shelf.Shelf.Renamed"
    name: str


class Closed(DomainEvent):
    TOPIC = "shelf.Shelf.Closed"


class RequestMade(DomainEvent):
    TOPIC = "shelf.Request.Made"
    names: list[str]


class Shelf(OrgAggregate):
    TOPIC = "shelf.Shelf"

    Opened, Renamed, Closed = Opened, Renamed, Closed  # the aggregate lists its events, to load them

    @event(Opened)
    def __init__(self, name: str) -> None:
        self.name = name

    @event(Renamed)
    def _rename(self, name: str) -> None:
        self.name = name

    @event(Closed)
    def _close(self) -> None: ...


class Request(OrgAggregate):
    TOPIC = "shelf.Request"

    @event(RequestMade)
    def __init__(self, names: list[str]) -> None: ...


metadata = MetaData()
shelves = Table(
    "shelf_shelves", metadata, Column("id", String(36), primary_key=True), Column("name", String(50), unique=True)
)
NAMES = UniqueValue(shelves.c.name, projection="shelf.shelves", taken_by=[Opened, Renamed], freed_by=[Closed])


class Shelves(Projection):
    name = "shelf.shelves"
    metadata = metadata
    event_types = frozenset({Opened.TOPIC, Renamed.TOPIC, Closed.TOPIC})

    def handle(self, conn, ev) -> None:
        row = shelves.c.id == ev.stream_id
        if ev.event_type == Closed.TOPIC:
            conn.execute(delete(shelves).where(row))
        elif NAMES.other(conn, ev.data["name"], ev.stream_id) is not None:
            return
        elif ev.event_type == Opened.TOPIC:
            conn.execute(insert(shelves).values(id=ev.stream_id, name=ev.data["name"]))
        else:
            conn.execute(update(shelves).where(row).values(name=ev.data["name"]))


def make_module() -> Module:
    module = Module(
        namespace="shelf",
        version="1.0.0",
        publisher="platform",
        org_api=">=3.2,<4",
        permissions={"shelf:write": {"org": "admin"}},
    )
    module.aggregate(Shelf, read_permission="shelf:write")
    module.aggregate(Request, read_permission="shelf:write")
    module.projection(Shelves())

    def free(ctx: CommandCtx, name: str, own: str | None = None) -> None:
        if ctx.holder_of(NAMES, name) not in (None, own):
            raise CommandRejected(f"a shelf named {name!r} exists")

    @module.command(CommandRef[Named]("shelf.Shelf.open", creates=True), aggregate=Shelf, permission="shelf:write")
    def open_(ctx: CommandCtx, payload: Named) -> Shelf:
        free(ctx, payload.name)
        return Shelf(name=payload.name)

    @module.command(CommandRef[Named]("shelf.Shelf.rename"), aggregate=Shelf, permission="shelf:write")
    def rename(ctx: CommandCtx, shelf: Shelf, payload: Named) -> None:
        free(ctx, payload.name, own=shelf.id)
        shelf._rename(name=payload.name)

    @module.command(CommandRef[NoPayload]("shelf.Shelf.close"), aggregate=Shelf, permission="shelf:write")
    def close(ctx: CommandCtx, shelf: Shelf, payload: NoPayload) -> None:
        shelf._close()

    @module.command(CommandRef[Asked]("shelf.Request.make", creates=True), aggregate=Request, permission="shelf:write")
    def make(ctx: CommandCtx, payload: Asked) -> Request:
        return Request(names=payload.names)

    @module.reaction(RequestMade.TOPIC)
    def on_request(ctx: ReactionCtx, ev) -> None:
        for name in ev.data["names"]:
            try:
                ctx.dispatch("shelf.Shelf", "open", {"name": name})
            except CommandRejected:
                pass  # there is one already

    return module


@pytest.fixture
def first_party_modules():
    return [make_module()]


# -- the four kinds, seen the same way -----------------------------------------------------------------


@dataclass
class Kind:
    org: Any
    topic: str
    create_command: str
    free_command: str
    projection: str
    created: str
    payload: dict[str, Any]
    table: Table
    state: str | None = None  # the state of a live row, for a table that keeps the others

    def create(self, name: str) -> str:
        return self.org.commands.execute(
            A, self.topic, self.create_command, {**self.payload, "name": name}
        ).aggregate_id

    def free(self, aggregate_id: str) -> None:
        self.org.commands.execute(A, self.topic, self.free_command, {}, aggregate_id)

    def in_log(self, name: str) -> list[str]:
        found = self.org.store.read(after=0, limit=1000, filter=EventFilter.of(event_types=[self.created]))
        return [e.stream_id for e in found if e.data["name"] == name]

    def listed(self, name: str) -> list[str]:
        """Ids in the list, once it followed the log; it must be running."""
        self.org.catch_up()
        assert self.org.followers.status()[self.projection]["status"] == "running"
        stmt = select(self.table.c.id).where(self.table.c.name == name)
        if self.state is not None:
            stmt = stmt.where(self.table.c.state == self.state)
        with self.org.read_engine.connect() as conn:
            return list(conn.execute(stmt).scalars())

    def twice_in_an_old_log(self, name: str) -> tuple[str, str]:
        """What an org up to 0.401.3 may have in its log, written without the command."""
        context, ids = AppendContext(actor="org|test", module=self.topic.split(".")[0]), []
        for _ in range(2):
            agg = self.org.registry.aggregates[self.topic].cls(**self._initial(name))
            self.org.store.append_aggregates(agg, context=context)
            ids.append(str(agg.id))
        return ids[0], ids[1]

    def _initial(self, name: str) -> dict[str, Any]:
        values = {**self.payload, "name": name}
        if self.topic == "secrets.Secret":
            values["value_id"] = f"value-{len(self.in_log(name))}"
        if self.topic == "org.Host":
            values["enrolled_by"] = "org|test"
        return values


def kind_of(org, kind: str) -> Kind:
    if kind == "secret":
        from tgzr.orgs.org.builtin.secrets import secrets_table

        payload = {"description": "", "value": "v"}
        created = "secrets.Secret.Created"
        return Kind(org, "secrets.Secret", "create", "delete", "secrets.secrets", created, payload, secrets_table)
    if kind == "reactor":
        from tgzr.orgs.org.builtin.reactors import org_reactors

        payload = {
            "package": "acme.bridge",
            "version": "1.0",
            "publisher": "platform",
            "service_id": add_service(org, "svc"),
            "placement": "lan",
            "script": "",
        }
        created = "org.Reactor.Declared"
        return Kind(org, "org.Reactor", "declare", "remove", "org.reactors", created, payload, org_reactors, "declared")
    if kind == "host":
        from tgzr.orgs.org.builtin.hosts import org_hosts

        payload = {"secret_hash": "0" * 64}
        return Kind(
            org, "org.Host", "enroll", "remove", "org.hosts", "org.Host.Enrolled", payload, org_hosts, "enrolled"
        )
    return Kind(org, "shelf.Shelf", "open", "close", "shelf.shelves", Opened.TOPIC, {}, shelves)


@pytest.fixture(params=["secret", "reactor", "host", "module"])
def kind(request, org) -> Kind:
    return kind_of(org, request.param)


def names_of(which: str) -> UniqueValue:
    from tgzr.orgs.org.builtin import reactors, secrets

    return {"secret": secrets.NAMES, "reactor": reactors.NAMES, "module": NAMES}[which]


def everyone_looks_first(monkeypatch, parties: int) -> list[Any]:
    """The first ``parties`` look-ups wait for each other: everyone looks before anyone writes.
    Returns the values looked up, one entry for each look."""
    barrier, real, seen, lock = threading.Barrier(parties), UniqueValue.followed, [], threading.Lock()

    def followed(self, held, after, read_events, value, pending=()):
        found = real(self, held, after, read_events, value, pending)
        with lock:
            seen.append(value)
            wait = len(seen) <= parties
        if wait:
            barrier.wait(10)
        return found

    monkeypatch.setattr(UniqueValue, "followed", followed)
    return seen


def together(*calls) -> list[Any]:
    results: list[Any] = []

    def run(call) -> None:
        try:
            results.append(call())
        except Exception as e:  # noqa: BLE001
            results.append(e)

    threads = [threading.Thread(target=run, args=(c,)) for c in calls]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


# -- creating ------------------------------------------------------------------------------------------


def test_one_is_created_when_everyone_looked_before_anyone_wrote(kind, monkeypatch):
    everyone_looks_first(monkeypatch, 3)
    results = together(*[lambda: kind.create("same")] * 3)
    refused = [r for r in results if isinstance(r, CommandRejected)]
    [made] = [r for r in results if isinstance(r, str)]
    assert len(refused) == 2 and all("'same'" in str(r) for r in refused), results
    assert kind.in_log("same") == kind.listed("same") == [made]


def test_different_names_at_the_same_moment_are_all_created(kind, monkeypatch):
    everyone_looks_first(monkeypatch, 4)
    results = together(*[lambda n=n: kind.create(f"thing{n}") for n in range(4)])
    assert all(isinstance(r, str) for r in results), results
    assert all(len(kind.listed(f"thing{n}")) == 1 for n in range(4))


def test_the_list_may_be_late_or_stopped(kind):
    first = kind.create("same")  # nothing follows the log here: the list does not have it yet
    with pytest.raises(CommandRejected, match="'same'"):
        kind.create("same")
    kind.free(first)  # known from the log as well: the name is free again
    second = kind.create("same")
    with pytest.raises(CommandRejected):
        kind.create("same")
    assert kind.listed("same") == [second]


def test_a_list_being_rebuilt_frees_no_name(kind):
    made = kind.create("same")
    assert kind.listed("same") == [made]
    kind.org.followers.rebuild(kind.projection, wait=False)  # emptied, back at the start of the log
    with pytest.raises(CommandRejected):
        kind.create("same")
    assert kind.listed("same") == [made]


def test_the_command_line_declares_a_name_once(tmp_path, monkeypatch, issuer):
    """Nothing follows the log between two commands."""
    import re

    from click.testing import CliRunner
    from test_cli import _project_with_issuer
    from tgzr.orgs.org.cli import main

    project = _project_with_issuer(tmp_path, monkeypatch)

    def run(*args: str):
        return CliRunner().invoke(main, ["--project-dir", str(project), *args])

    assert run("migrate").exit_code == 0
    service = re.search(r"service (\S+) registered", run("services", "create", "svc").output)
    assert service is not None
    declare = ("reactors", "declare", "bridge", "--package", "acme.bridge", "--publisher", "platform")
    assert run("services", "list").exit_code == 0  # the list of services has the new one
    assert run(*declare, "--service", service.group(1)).exit_code == 0
    again = run(*declare, "--service", service.group(1))
    assert again.exit_code == 1 and "already declared" in again.output
    listed = run("reactors", "list")
    assert listed.exit_code == 0 and listed.output.count("bridge  acme.bridge") == 1


# -- a log that already holds a name twice -----------------------------------------------------------------


@pytest.mark.parametrize("which", ["secret", "reactor", "module"])
def test_an_old_log_with_a_name_twice_is_followed_and_rebuilt(org, which):
    kind = kind_of(org, which)
    first, second = kind.twice_in_an_old_log("same")
    assert kind.listed("same") == [first]
    with pytest.raises(CommandRejected):
        kind.create("same")
    org.projections.get(kind.projection).rebuild()
    assert kind.listed("same") == [first]
    # Removed means removed: the one left out does not take its place.
    kind.free(first)
    assert kind.listed("same") == []
    org.followers.rebuild(kind.projection, wait=False)
    context = CommandCtx(org.commands.module_context(kind.topic.split(".")[0]), A)
    assert context.holder_of(names_of(which), "same") is None  # nor while the list is being rebuilt
    assert kind.listed("same") == []
    third = kind.create("same")
    kind.free(second)  # by its id
    assert kind.listed("same") == [third]


def test_a_list_halted_by_an_older_version_resumes(org):
    kind = kind_of(org, "secret")
    first, _ = kind.twice_in_an_old_log("same")
    org.followers.setup()
    state = org.followers._state(kind.projection)
    state.status, state.attempts = "halted", 5
    org.followers._save_status(state)
    org.catch_up()
    assert org.followers.status()[kind.projection]["status"] == "halted"
    org.followers.resume(kind.projection)
    assert kind.listed("same") == [first]


def test_what_is_removed_stays_out_with_an_old_log(org, issuer):
    """A reactor listed twice in the log: its token is refused once the listed one is removed."""
    from tgzr.orgs.org.api.hosts import lan_reactors

    kind = kind_of(org, "reactor")
    first, _ = kind.twice_in_an_old_log("bridge")
    assert kind.listed("bridge") == [first]
    org.service_book.refresh()
    token, _ = org.service_tokens.issue(kind.payload["service_id"], reactor="bridge", host="org")
    assert org.authenticator.authenticate(token).kind == "service"
    kind.free(first)
    org.catch_up()
    assert lan_reactors(org) == []
    with pytest.raises(AuthError, match="no longer declared"):
        org.authenticator.authenticate(token)


def test_a_secret_left_out_is_never_read_and_can_be_erased(org, issuer):
    kind = kind_of(org, "secret")
    ben = org.authenticator.authenticate(member_token(org, issuer, "ben", "member"))
    kind.payload["value"] = "first-value"
    first = kind.create("tok")
    from tgzr.orgs.org.builtin.secrets import Secret

    late = Secret(name="tok", description="", value_id="late", value="late-value")
    org.store.append_aggregates(late, context=AppendContext(actor="org|test", module="secrets"))
    grant(org, f"secret:{first}#user@user:{ISSUER}|ben")
    org.catch_up()
    assert org.queries.run(ben, "secrets", "reveal", {"name": "tok"}).value == "first-value"
    kind.free(late.id)
    org.catch_up()
    [created] = org.store.read(
        after=0, limit=10, filter=EventFilter.of(stream_ids=[late.id], event_types=["secrets.Secret.Created"])
    )
    assert created.data["value"] is None  # erased from the log
    assert org.queries.run(ben, "secrets", "reveal", {"name": "tok"}).value == "first-value"


def test_removing_one_of_two_hosts_with_a_name_cuts_off_that_one_only(org):
    """Hosts have no unique index: an old log keeps both, each with its own credential."""
    kind = kind_of(org, "host")
    first, second = kind.twice_in_an_old_log("farm")
    assert sorted(kind.listed("farm")) == sorted([first, second])
    service = add_service(org, "svc")
    org.service_book.refresh()
    tokens = {h: org.service_tokens.issue(service, host=h)[0] for h in (first, second)}
    kind.free(first)
    with pytest.raises(CommandRejected):  # the other one has the name
        kind.create("farm")
    org.catch_up()
    with pytest.raises(AuthError, match="was removed"):
        org.authenticator.authenticate(tokens[first])
    assert org.authenticator.authenticate(tokens[second]).kind == "service"


def test_a_removed_host_stays_out_when_another_takes_its_name(org):
    kind = kind_of(org, "host")
    service = add_service(org, "svc")
    org.service_book.refresh()
    old = kind.create("farm")
    token, _ = org.service_tokens.issue(service, host=old)
    kind.free(old)
    kind.create("farm")
    org.catch_up()
    with pytest.raises(AuthError, match="was removed"):
        org.authenticator.authenticate(token)


# -- for the modules of others ---------------------------------------------------------------------------


def test_renaming_takes_a_name_and_frees_the_one_before(org):
    kind = kind_of(org, "module")

    def rename(shelf_id: str, name: str) -> None:
        org.commands.execute(A, "shelf.Shelf", "rename", {"name": name}, shelf_id)

    one, two = kind.create("a"), kind.create("b")
    with pytest.raises(CommandRejected):
        rename(two, "a")
    rename(one, "a")  # its own name
    rename(one, "c")
    rename(two, "a")
    with pytest.raises(CommandRejected):
        kind.create("c")
    kind.create("b")
    assert kind.listed("c") == [one] and kind.listed("a") == [two] and len(kind.listed("b")) == 1


def test_a_reaction_names_each_thing_once(org):
    """Its commands are saved together: the second sees what the first is about to make."""
    kind = kind_of(org, "module")
    kind.create("taken")
    org.commands.execute(A, "shelf.Request", "make", {"names": ["new", "new", "taken"]})
    org.catch_up()
    assert org.followers.dead_letters() == []
    assert len(kind.in_log("new")) == len(kind.in_log("taken")) == 1


def test_a_reaction_decides_again_when_someone_was_faster(org, monkeypatch):
    kind, real, faster = kind_of(org, "module"), UniqueValue.followed, []

    def followed(self, held, after, read_events, value, pending=()):
        found = real(self, held, after, read_events, value, pending)
        if not faster:  # someone takes the name right after the reaction looked
            faster.append(True)
            faster.append(kind.create("new"))
        return found

    org.commands.execute(A, "shelf.Request", "make", {"names": ["new"]})
    monkeypatch.setattr(UniqueValue, "followed", followed)
    org.catch_up()
    assert org.followers.dead_letters() == []
    assert kind.in_log("new") == kind.listed("new") == [faster[1]]


def test_a_module_uses_its_own_projections_only(org):
    theirs = UniqueValue(shelves.c.name, projection="org.hosts", taken_by=[Opened])
    with pytest.raises(OwnershipError):
        CommandCtx(org.commands.module_context("shelf"), A).holder_of(theirs, "a")


def test_the_events_are_named():
    with pytest.raises(ValueError, match="taken_by"):
        UniqueValue(shelves.c.name, projection="shelf.shelves", taken_by=[])

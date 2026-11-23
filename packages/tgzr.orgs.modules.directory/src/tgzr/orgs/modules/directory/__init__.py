"""directory: the people of the organization.

Names and emails are personal data, encrypted per person (data subject = the
Person aggregate) and erasable.

People are linked to org members (D52): when a member first signs in, the
``register_member`` reaction links the person with the same email, or
registers a new one.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field
from sqlalchemy import Boolean, Column, Integer, MetaData, String, Table, func, insert, select, update
from tgzr.orgs.org.modules import (
    CommandCtx,
    CommandRejected,
    Module,
    NoPayload,
    OrgAggregate,
    Projection,
    QueryCtx,
    ReactionCtx,
    StoredEvent,
    event,
)

from ._version import __version__

module = Module(
    namespace="directory",
    version=__version__,  # from the git tag (hatch-vcs)
    publisher="platform",
    org_api=">=1,<2",
    description="People directory",
    migrations=Path(__file__).parent / "migrations",
)


# -- aggregate ---------------------------------------------------------------


class Person(OrgAggregate):
    TOPIC = "directory.Person"

    class Registered(OrgAggregate.Created):
        TOPIC = "directory.Person.Registered"
        PERSONAL_FIELDS = ("name", "email")
        name: str
        email: str
        member_id: str | None = None  # the org member (D52); absent from older events

    class Renamed(OrgAggregate.Event):
        TOPIC = "directory.Person.Renamed"
        PERSONAL_FIELDS = ("name",)
        name: str

    class EmailChanged(OrgAggregate.Event):
        TOPIC = "directory.Person.EmailChanged"
        PERSONAL_FIELDS = ("email",)
        email: str

    class Archived(OrgAggregate.Event):
        TOPIC = "directory.Person.Archived"

    class LinkedToMember(OrgAggregate.Event):
        TOPIC = "directory.Person.LinkedToMember"
        member_id: str

    @event(Registered)
    def __init__(self, name: str, email: str, member_id: str | None = None) -> None:
        self.name = name
        self.email = email
        self.member_id = member_id
        self.archived = False

    @event(LinkedToMember)
    def _link_to_member(self, member_id: str) -> None:
        self.member_id = member_id

    @event(Renamed)
    def _rename(self, name: str) -> None:
        self.name = name

    @event(EmailChanged)
    def _change_email(self, email: str) -> None:
        self.email = email

    @event(Archived)
    def _archive(self) -> None:
        self.archived = True


module.aggregate(Person, read_permission="directory:read")


# -- commands -----------------------------------------------------------------


class RegisterPerson(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+$")
    member_id: str | None = Field(default=None, max_length=64, description="The org member this person is")


class LinkToMember(BaseModel):
    member_id: str = Field(min_length=1, max_length=64)


class RenamePerson(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class ChangeEmail(BaseModel):
    email: str = Field(min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+$")


@module.command(Person, "register", permission="directory:write", creates=True)
def register(ctx: CommandCtx, payload: RegisterPerson) -> Person:
    """Add a person to the directory."""
    return Person(name=payload.name, email=payload.email, member_id=payload.member_id)


@module.command(Person, "rename", permission="directory:write")
def rename(ctx: CommandCtx, person: Person, payload: RenamePerson) -> None:
    if person.archived:
        raise CommandRejected("person is archived")
    if payload.name != person.name:
        person._rename(name=payload.name)


@module.command(Person, "change_email", permission="directory:write")
def change_email(ctx: CommandCtx, person: Person, payload: ChangeEmail) -> None:
    if person.archived:
        raise CommandRejected("person is archived")
    if payload.email != person.email:
        person._change_email(email=payload.email)


@module.command(Person, "link_to_member", permission="directory:admin")
def link_to_member(ctx: CommandCtx, person: Person, payload: LinkToMember) -> None:
    """Record which org member this person is."""
    if person.archived:
        raise CommandRejected("person is archived")
    if person.member_id not in (None, payload.member_id):
        raise CommandRejected("person is linked to another member")
    if person.member_id is None:
        person._link_to_member(member_id=payload.member_id)


@module.command(Person, "archive", permission="directory:admin")
def archive(ctx: CommandCtx, person: Person, payload: NoPayload) -> None:
    """Archive a person (they stay in the log; erasure is a separate org operation)."""
    if not person.archived:
        person._archive()


# -- projection and queries ------------------------------------------------------

metadata = MetaData()
people = Table(
    "directory_people",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("name", String, nullable=True),
    Column("email", String, nullable=True),
    Column("archived", Boolean, nullable=False, default=False),
    Column("version", Integer, nullable=False),
    Column("member_id", String(64), nullable=True, index=True),  # 0002
)


class PeopleProjection(Projection):
    name = "directory.people"
    metadata = metadata
    holds_personal_data = True

    def handle(self, conn, ev: StoredEvent) -> None:
        t = people
        match ev.event_type:
            case "directory.Person.Registered":
                conn.execute(
                    insert(t).values(
                        id=ev.aggregate_id,
                        name=ev.data["name"],
                        email=ev.data["email"],
                        archived=False,
                        version=ev.aggregate_version,
                        member_id=ev.data.get("member_id"),
                    )
                )
            case "directory.Person.Renamed":
                conn.execute(
                    update(t)
                    .where(t.c.id == ev.aggregate_id)
                    .values(name=ev.data["name"], version=ev.aggregate_version)
                )
            case "directory.Person.EmailChanged":
                conn.execute(
                    update(t)
                    .where(t.c.id == ev.aggregate_id)
                    .values(email=ev.data["email"], version=ev.aggregate_version)
                )
            case "directory.Person.LinkedToMember":
                conn.execute(
                    update(t)
                    .where(t.c.id == ev.aggregate_id)
                    .values(member_id=ev.data["member_id"], version=ev.aggregate_version)
                )
            case "directory.Person.Archived":
                conn.execute(
                    update(t).where(t.c.id == ev.aggregate_id).values(archived=True, version=ev.aggregate_version)
                )


module.projection(PeopleProjection())


class PersonRow(BaseModel):
    id: str
    name: str | None
    email: str | None
    archived: bool
    version: int
    member_id: str | None = None


class PeopleParams(BaseModel):
    include_archived: bool = False


@module.query("people", permission="directory:read")
def list_people(ctx: QueryCtx, params: PeopleParams) -> list[PersonRow]:
    """People in the directory (erased people show null name and email)."""
    q = select(people).order_by(people.c.name, people.c.id)
    if not params.include_archived:
        q = q.where(people.c.archived.is_(False))
    return [PersonRow.model_validate(r._mapping) for r in ctx.conn.execute(q)]


# -- reaction: org members (D52) -------------------------------------------------


@module.reaction("org.Member.Activated")
def register_member(ctx: ReactionCtx, ev: StoredEvent) -> None:
    """When an org member first signs in, link the person with the same email,
    or register them. Replays find the person already linked."""
    member_id = ev.aggregate_id
    name, email = ev.data.get("name"), ev.data.get("email")
    if not email:
        return  # the member was erased meanwhile
    if not ctx.module.wait_for_projection("directory.people", ev.position, timeout=30):
        raise TimeoutError("directory.people did not catch up")  # retried by the runner
    t = people
    with ctx.module.read_connection() as conn:
        if conn.execute(select(t.c.id).where(t.c.member_id == member_id)).first():
            return
        same_email = conn.execute(
            select(t.c.id)
            .where(func.lower(t.c.email) == email.lower(), t.c.archived.is_(False), t.c.member_id.is_(None))
            .order_by(t.c.id)
        ).first()
    if same_email:
        ctx.dispatch("directory.Person", "link_to_member", {"member_id": member_id}, aggregate_id=same_email.id)
    else:
        ctx.dispatch("directory.Person", "register", {"name": name or email, "email": email, "member_id": member_id})

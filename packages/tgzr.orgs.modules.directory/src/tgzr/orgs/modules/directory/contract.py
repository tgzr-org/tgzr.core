"""The directory module's contract (V3-D10): events, models and typed handles.

Imports only pydantic and ``tgzr.orgs.contract`` (no org): clients call it typed::

    from tgzr.orgs.modules.directory import contract as directory

    session.command(directory.register_person, directory.RegisterPerson(name="Ada", email="ada@x.io"))
    people = session.query(directory.people, directory.PeopleParams())   # -> list[PersonRow]

Names and emails are personal data (``PERSONAL_FIELDS``), encrypted per person.
"""

from __future__ import annotations

from pydantic import BaseModel, Field
from tgzr.orgs.contract import CommandRef, DomainEvent, NoPayload, OrgRelationRef, QueryRef

# The org relation directory editors hold (V3-D84, module API 3.0; proposal under review):
# org:self#directory:editor@group:hr#member grants directory:write.
EDITOR = OrgRelationRef(
    "directory",
    "editor",
    title="Directory editors",
    description="Register, rename and link people in the directory.",
)

__all__ = [
    "EDITOR",
    "ChangeEmail",
    "LinkToMember",
    "NoPayload",
    "PeopleParams",
    "PersonArchived",
    "PersonEmailChanged",
    "PersonLinkedToMember",
    "PersonRegistered",
    "PersonRenamed",
    "PersonRow",
    "RegisterPerson",
    "RenamePerson",
    "archive_person",
    "change_email",
    "link_to_member",
    "people",
    "register_person",
    "rename_person",
]

# -- events ------------------------------------------------------------------------------


class PersonRegistered(DomainEvent):
    TOPIC = "directory.Person.Registered"
    PERSONAL_FIELDS = ("name", "email")
    name: str
    email: str
    member_id: str | None = None  # the org member (D52)


class PersonRenamed(DomainEvent):
    TOPIC = "directory.Person.Renamed"
    PERSONAL_FIELDS = ("name",)
    name: str


class PersonEmailChanged(DomainEvent):
    TOPIC = "directory.Person.EmailChanged"
    PERSONAL_FIELDS = ("email",)
    email: str


class PersonArchived(DomainEvent):
    TOPIC = "directory.Person.Archived"


class PersonLinkedToMember(DomainEvent):
    TOPIC = "directory.Person.LinkedToMember"
    member_id: str


# -- commands ----------------------------------------------------------------------------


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


register_person = CommandRef[RegisterPerson]("directory.Person.register", creates=True)
rename_person = CommandRef[RenamePerson]("directory.Person.rename")
change_email = CommandRef[ChangeEmail]("directory.Person.change_email")
link_to_member = CommandRef[LinkToMember]("directory.Person.link_to_member")
archive_person = CommandRef[NoPayload]("directory.Person.archive")

# -- queries -----------------------------------------------------------------------------


class PersonRow(BaseModel):
    id: str
    name: str | None
    email: str | None
    archived: bool
    version: int
    member_id: str | None = None


class PeopleParams(BaseModel):
    include_archived: bool = False


people = QueryRef[PeopleParams, list[PersonRow]]("directory.people")

"""points_client: contract (V3-D89). Importable without the org.

An admin chooses this org's **points org** once, for every app: the settings key
``points_client.points_org``, among the linked orgs that have the ``points`` module (this org
too, when it has it). ``status`` says whether it can be used, in words for people.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field
from tgzr.orgs.contract import NoParams, QueryRef, SettingsKeyRef

NAMESPACE = "points_client"

# The app name of the link's service connection (cross-org.md): the points org grants it, and the
# desktop then gives this org's client the member's own token for the points org.
CONNECTION = "points_client"

# Reasons of refusals (CommandRejected(reason=...)).
NOT_READY = "no_points_org"
BAD_RECEIPT = "bad_receipt"


class PointsOrg(BaseModel):
    url: str = Field(
        default="",
        max_length=500,
        title="Points org",
        description="The linked org that holds the boosts and trust of this org's members",
        json_schema_extra={"x-tgzr-choices": {"query": "points_client.candidates", "value": "url", "label": "name"}},
    )


points_org_key = SettingsKeyRef[PointsOrg]("points_client.points_org")

State = Literal[
    "ready",
    "not_chosen",
    "unavailable",  # the link ended, or that org no longer has the points module
    "unreachable",  # it does not answer now
]


class Status(BaseModel):
    state: State
    message: str = Field(default="", description="What is wrong and what to do, for people; empty when ready")
    url: str = Field(default="", description="The points org")
    name: str = ""
    here: bool = Field(default=False, description="This org is its own points org")
    org_url: str = Field(default="", description="This org, as the points org names it: who is paid")


class Candidate(BaseModel):
    url: str
    name: str


class PeopleParams(BaseModel):
    members: list[str] = Field(max_length=200, description="Member ids of this org")


class ActorsParams(BaseModel):
    actors: list[str] = Field(max_length=200, description="<issuer>|<subject> each")


class Person(BaseModel):
    member: str = Field(description="Their member id in this org")
    name: str = Field(default="", description="Their name in this org; empty when it knows none")


status = QueryRef[NoParams, Status]("points_client.status")
candidates = QueryRef[NoParams, list[Candidate]]("points_client.candidates")
people = QueryRef[PeopleParams, dict[str, str]]("points_client.people")
members = QueryRef[ActorsParams, dict[str, Person]]("points_client.members")

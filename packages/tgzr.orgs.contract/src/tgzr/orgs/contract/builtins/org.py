"""The ``org`` builtin's contract: members (D52), the join policy (V3-D38), module
changes (D47), the publisher policy (V3-D26) and erasure records.

Services are in :mod:`.services`. There are no roles (V3-D84): invitations and the join
policy carry ``groups``, written as group memberships when the member activates.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator
from tgzr.orgs.contract.refs import CommandRef, NoParams, NoPayload, QueryRef

__all__ = [
    "GROUP_NAME_PATTERN",
    "LookupParams",
    "LookupRow",
    "lookup",
    "LOG_FORMAT",
    "LOG_STARTED",
    "LOG_STREAM_ID",
    "MEMBERSHIP_POLICY_STREAM_ID",
    "StartLog",
    "start_log",
    "MembershipPolicyRow",
    "SetMembershipPolicy",
    "membership_policy",
    "set_membership_policy",
    "PUBLISHER_POLICY_STREAM_ID",
    "PublisherPolicyRow",
    "SetPublisherPolicy",
    "SubjectErasedRow",
    "publisher_policy",
    "record_subject_erased",
    "reset_publisher_policy",
    "set_publisher_policy",
    "ActivateMember",
    "CompleteModuleChange",
    "InviteMember",
    "MemberRow",
    "MembersParams",
    "RefreshProfile",
    "RequestModuleChange",
    "SetDisplayName",
    "set_display_name",
    "activate_member",
    "complete_module_change",
    "invite_member",
    "list_members",
    "attention",
    "Attention",
    "AttentionResult",
    "reactivate_member",
    "refresh_profile",
    "remove_member",
    "request_module_change",
    "suspend_member",
]


def split_list(value: Any) -> Any:
    """API callers may send ``"a:b, c:d"`` as well as a list."""
    return re.split(r"[\s,]+", value) if isinstance(value, str) else value


# -- members (D52) -------------------------------------------------------------------------


class _Groups(BaseModel):
    """Groups (ids, ``td`` for ``group:td``) the member joins when they activate (V3-D84)."""

    groups: list[str] = Field(default_factory=list[str])

    @field_validator("groups", mode="before")
    @classmethod
    def split_groups(cls, v: Any) -> Any:
        return split_list(v)


class InviteMember(_Groups):
    email: str = Field(min_length=3, max_length=320)


class ActivateMember(BaseModel):
    issuer: str = Field(min_length=1, max_length=500)
    subject: str = Field(min_length=1, max_length=255)
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=320)


class RefreshProfile(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=320)


class SetDisplayName(BaseModel):
    name: str = Field(max_length=60, description="What everyone sees in this org; empty: the sign-in's name")

    @field_validator("name")
    @classmethod
    def _one_line(cls, value: str) -> str:
        return " ".join("".join(c if c.isprintable() else " " for c in value).split())


class MemberRow(BaseModel):
    id: str
    email: str | None
    name: str | None  # what everyone sees
    account_name: str | None = None  # the sign-in's
    named: bool = False  # the member chose a display name
    issuer: str | None
    subject: str | None
    groups: list[str]  # the groups of the invitation (written as memberships at activation)
    state: str
    version: int


class MembersParams(BaseModel):
    include_removed: bool = False


invite_member = CommandRef[InviteMember]("org.Member.invite", creates=True)
suspend_member = CommandRef[NoPayload]("org.Member.suspend")
reactivate_member = CommandRef[NoPayload]("org.Member.reactivate")
remove_member = CommandRef[NoPayload]("org.Member.remove")
activate_member = CommandRef[ActivateMember]("org.Member.activate")  # the org itself only
refresh_profile = CommandRef[RefreshProfile]("org.Member.refresh_profile")  # the org itself only
set_display_name = CommandRef[SetDisplayName]("org.Member.set_display_name")  # the member themselves only
list_members = QueryRef[MembersParams, list[MemberRow]]("org.members")


# -- lookup (V3-D45): names for pickers and mentions, open to every member ---------------------

GROUP_NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$"


LOOKUP_ID_PATTERN = r"^(member:[A-Za-z0-9-]{1,64}|group:[A-Za-z0-9][A-Za-z0-9_.-]{0,99})$"


class LookupParams(BaseModel):
    """Members and groups matching ``text`` (in their names, case-insensitive), or, with
    ``group``, that group's members (direct and through nested groups), or, with ``ids``,
    those members and groups by id: their names for a picker prefilled with ids (in the
    order given; unknown or inactive members and unknown groups are left out; ``text``,
    ``group`` and ``limit`` do not apply, ``kinds`` does)."""

    text: str = Field(default="", max_length=100)
    group: str | None = Field(default=None, pattern=GROUP_NAME_PATTERN, description="A group's name")
    ids: list[str] | None = Field(default=None, max_length=200, description="member:<id> and group:<name>: their names")
    kinds: list[Literal["member", "group"]] = Field(default_factory=lambda: ["member", "group"])
    limit: int = Field(default=20, ge=1, le=100)

    @field_validator("ids")
    @classmethod
    def _ids(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        bad = [v for v in value if not re.match(LOOKUP_ID_PATTERN, v)]
        if bad:
            raise ValueError(f"ids are member:<id> or group:<name>: {bad[:5]}")
        return list(dict.fromkeys(value))


class LookupRow(BaseModel):
    kind: Literal["member", "group"]
    id: str  # "member:<member id>" or "group:<name>"
    name: str  # what users see: a member's display name, a group's name (never an email)


lookup = QueryRef[LookupParams, list[LookupRow]]("org.lookup")

# -- open membership (V3-D38) ---------------------------------------------------------------

# -- the log's first event (V3-D85, v0.400) ----------------------------------------------------

LOG_STREAM_ID = "6f1c2e3a-4b5d-5e6f-8a7b-9c0d1e2f3a4b"
LOG_STARTED = "org.Log.Started"
LOG_FORMAT = 1  # an org refuses a log that does not start with org.Log.Started at this format


class StartLog(BaseModel):
    """The first event of every org log since 0.400, written by ``migrate`` on an empty log.
    An org refuses to start on a log that does not begin with it (written before 0.400)."""

    format: int = LOG_FORMAT
    version: str  # the tgzr.orgs.org version that created the log


start_log = CommandRef[StartLog]("org.Log.start", creates=True)  # the org itself only

MEMBERSHIP_POLICY_STREAM_ID = "3d0b7c52-8e4f-5a19-b6c2-7f0e1d2a3b4c"


class SetMembershipPolicy(_Groups):
    """Open membership (V3-D38): with ``open``, any person of the org's issuer may sign in
    without an invitation and becomes a member of ``groups`` (for example ``public``).
    Off by default; a removed or suspended member stays refused."""

    open: bool = False


class MembershipPolicyRow(BaseModel):
    open: bool
    groups: list[str]


set_membership_policy = CommandRef[SetMembershipPolicy]("org.Membership.set_policy", creates=True)
membership_policy = QueryRef[NoParams, MembershipPolicyRow]("org.membership_policy")


class Attention(BaseModel):
    """What one module asks the caller to look at (module API 3.1)."""

    count: int
    text: str = Field(default="", description="What it is, for people: '2 wishes to accept or decline'")
    page: str = Field(default="", description="Where to see it: a page of the app of the module's name ('/inbox')")


class AttentionResult(BaseModel):
    """What needs the caller's attention (desktop.md badges)."""

    count: int
    by_module: dict[str, int] = {}
    details: dict[str, Attention] = Field(default={}, description="Of the modules that say what it is about")


attention = QueryRef[NoParams, AttentionResult]("org.attention")

# -- module changes (D47) ------------------------------------------------------------------


class RequestModuleChange(BaseModel):
    op: Literal["install", "upgrade", "uninstall", "pin"] = Field(
        description="pin: every module to its publisher's main index (the first of trusted_publishers)"
    )
    requirement: str | None = Field(
        default=None,
        description="install: a requirement ('name', 'name>=1.2') or, for development, a path. "
        "Several, separated by spaces, commas or lines, are installed together",
    )
    index: str | None = Field(default=None, description="install: one of the trusted publishers' index URLs")
    namespace: str | None = Field(default=None, description="upgrade, uninstall: the installed module")
    version: str | None = Field(default=None, description="upgrade: the version to install (default: the latest)")


class CompleteModuleChange(BaseModel):
    ok: bool
    error: str | None = None
    backup: str | None = None


request_module_change = CommandRef[RequestModuleChange]("org.ModuleChange.request", creates=True)
complete_module_change = CommandRef[CompleteModuleChange]("org.ModuleChange.complete")  # the org itself only

# -- the publisher policy (cross-org.md "Publisher policy", V3-D26) --------------------------

PUBLISHER_POLICY_STREAM_ID = "6f1c9a1e-2b7d-5c43-9e8f-0a1b2c3d4e5f"


class SetPublisherPolicy(BaseModel):
    """The publishers (name -> index URL) the desktops this org manages accept when
    they build environments, including environments of other orgs (V3-D26)."""

    accepted: dict[str, str] = Field(examples=[{"studio-a": "https://pkgs.studio-a.example/simple"}])


class PublisherPolicyRow(BaseModel):
    org: str  # the org's name, for messages
    accepted: dict[str, str]
    default: bool  # True: no policy set, the org's own trusted publishers


set_publisher_policy = CommandRef[SetPublisherPolicy]("org.PublisherPolicy.set", creates=True)
reset_publisher_policy = CommandRef[NoPayload]("org.PublisherPolicy.reset")
publisher_policy = QueryRef[NoParams, PublisherPolicyRow]("org.publisher_policy")

# -- erasures (bridges forward them) --------------------------------------------------------


class SubjectErasedRow(BaseModel):
    subject_id: str


record_subject_erased = CommandRef[SubjectErasedRow]("org.Subject.record_erased", creates=True)  # the org only

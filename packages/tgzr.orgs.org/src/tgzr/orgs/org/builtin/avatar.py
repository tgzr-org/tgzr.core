"""Built-in ``avatar`` module: what apps show for a member (V3-D81).

* **Avatars** (``avatar.Avatar``, one stream per member) hold the member's picture URL, a
  personal field whose data subject is the member: erasing the member erases it.
* **Members set their own** with ``set_picture`` (the desktop client does it after sign-in,
  from the OIDC profile, when it changed). Members read anyone's with ``avatar.avatars``.
* Later: badges and other decorations, pictures the org serves itself.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import Column, MetaData, String, Table, delete, insert, select
from tgzr.orgs.contract.builtins import avatar as contract
from tgzr.orgs.contract.builtins.avatar import AvatarRow, AvatarsParams, SetPicture
from tgzr.orgs.eventstore import AggregateNotFound
from tgzr.orgs.org.auth import AUTHENTICATED
from tgzr.orgs.org.modules import (
    CommandCtx,
    CommandRejected,
    Module,
    OrgAggregate,
    Projection,
    QueryCtx,
    StoredEvent,
    event,
)

NAMESPACE = "avatar"
PERM_READ = "avatar:read"
PROJECTION = "avatar.avatars"

_NS = uuid.UUID("5b8e2a64-1f3c-4c7e-8d2a-6e9f0b1c7a81")

module = Module(
    namespace=NAMESPACE,
    version="1.0.0",
    publisher="tgzr.orgs.org",
    description="Members' avatars (built in)",
    permissions={PERM_READ: {"org": "member"}},
)


def avatar_stream_id(member: str) -> str:
    return str(uuid.uuid5(_NS, f"avatar|{member}"))


class Avatar(OrgAggregate):
    TOPIC = "avatar.Avatar"

    member: str = ""
    picture: str | None = None

    class PictureSet(OrgAggregate.Event):
        TOPIC = "avatar.Avatar.PictureSet"
        PERSONAL_FIELDS = ("picture",)
        DATA_SUBJECT = "member"
        member: str
        picture: str | None

    @event(PictureSet)
    def _set_picture(self, member: str, picture: str | None) -> None:
        self.member, self.picture = member, picture


module.aggregate(Avatar, read_permission=PERM_READ)

# -- projection -----------------------------------------------------------------------------

metadata = MetaData()
avatars_table = Table(
    "avatar_avatars",
    metadata,
    Column("member", String(64), primary_key=True),
    Column("picture", String(2000), nullable=True),
)


class AvatarsProjection(Projection):
    name = PROJECTION
    metadata = metadata
    holds_personal_data = True
    event_types = frozenset({"avatar.Avatar.PictureSet"})

    def handle(self, conn: Any, ev: StoredEvent) -> None:
        d = ev.data
        t = avatars_table
        conn.execute(delete(t).where(t.c.member == d["member"]))
        conn.execute(insert(t).values(member=d["member"], picture=d.get("picture")))  # None once erased


module.projection(AvatarsProjection())

# -- commands and queries -------------------------------------------------------------------


@module.command(contract.set_picture, aggregate=Avatar, permission=AUTHENTICATED, creates=True)
def set_picture(ctx: CommandCtx, payload: SetPicture) -> Avatar:
    """The calling member's picture. Nothing is recorded when it is unchanged."""
    member = ctx.member_id
    if member is None:
        raise CommandRejected("only members have an avatar")
    sid = avatar_stream_id(member)
    try:
        agg = ctx.load(Avatar, sid)
    except AggregateNotFound:
        agg = Avatar.blank(sid)
    if agg.version == 0 or agg.picture != payload.picture:
        agg._set_picture(member=member, picture=payload.picture)
    return agg


@module.query(contract.avatars, permission=PERM_READ)
def avatars(ctx: QueryCtx, params: AvatarsParams) -> list[AvatarRow]:
    """One row per member asked; no picture for a member without one (or unknown)."""
    t = avatars_table
    found = {r.member: r.picture for r in ctx.conn.execute(select(t).where(t.c.member.in_(params.members)))}
    return [AvatarRow(member=m, picture=found.get(m)) for m in dict.fromkeys(params.members)]


__all__ = ["avatar_stream_id", "module"]

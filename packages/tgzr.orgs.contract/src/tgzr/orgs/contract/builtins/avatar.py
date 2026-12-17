"""The ``avatar`` builtin's contract (V3-D81): what apps show for a member.

Each member has an avatar: for now, their picture URL (the desktop client sets it from the
member's OIDC profile after sign-in). Apps read anyone's, and show the member's initial when
there is no picture::

    rows = session.query(avatar.avatars, avatar.AvatarsParams(members=["<member id>", ...]))
    session.command(avatar.set_picture, avatar.SetPicture(picture="https://..."))
"""

from __future__ import annotations

from pydantic import BaseModel, Field
from tgzr.orgs.contract.refs import CommandRef, QueryRef

__all__ = ["AvatarRow", "AvatarsParams", "SetPicture", "avatars", "set_picture"]

PICTURE_PATTERN = r"^https?://\S+$"


class SetPicture(BaseModel):
    picture: str | None = Field(
        default=None, max_length=2000, pattern=PICTURE_PATTERN, description="An http(s) URL; none for no picture"
    )


class AvatarsParams(BaseModel):
    members: list[str] = Field(max_length=500, description="Member ids")


class AvatarRow(BaseModel):
    member: str
    picture: str | None = None


set_picture = CommandRef[SetPicture]("avatar.Avatar.set_picture", creates=True)
avatars = QueryRef[AvatarsParams, list[AvatarRow]]("avatar.avatars")

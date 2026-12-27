"""Who the people of the points org are here: their name and picture in this org, when they are
members of it (all blocking)."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass

from tgzr.edge.nice_apps.points.app import session
from tgzr.libs.nice.controls.person_avatar import person_avatar
from tgzr.orgs.contract.builtins import avatar
from tgzr.orgs.modules.points_client import contract as client

log = logging.getLogger("tgzr.edge.nice_apps.points")


@dataclass(frozen=True)
class Known:
    member: str = ""  # their member id in this org; empty: not a member
    name: str = ""
    picture: str | None = None


_known: dict[str, Known] = {}  # <issuer>|<subject> -> who they are here, once read


def look_up(actors: Iterable[str]) -> None:
    """Read those not known yet. What fails is only a detail: they show without a picture."""
    missing = sorted(set(actors) - {"", *_known})[:200]
    if not missing:
        return
    try:
        s = session()
        found = s.query(client.members, {"actors": missing})
        ids = [p.member for p in found.values()]
        rows = s.query(avatar.avatars, {"members": ids}) if ids else []
        pictures = {row.member: row.picture for row in rows}
    except Exception as e:  # noqa: BLE001
        log.info("points: people not read: %s", e)
        return
    for actor in missing:
        p = found.get(actor)
        _known[actor] = Known(p.member, p.name, pictures.get(p.member)) if p is not None else Known()


def name_of(actor: str, elsewhere: str = "") -> str:
    """Their name here, else the one the points org knows (``elsewhere``)."""
    return _known.get(actor, Known()).name or elsewhere or "someone"


def face(actor: str, name: str, size: int = 28) -> None:
    known = _known.get(actor, Known())
    person_avatar(known.member or actor, name, picture=known.picture, size=size)

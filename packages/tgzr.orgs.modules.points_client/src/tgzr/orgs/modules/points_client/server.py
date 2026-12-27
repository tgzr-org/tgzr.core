"""points_client, org side (needs ``tgzr.orgs.modules.points_client[org]``), V3-D89, wishes.md.

Other modules that charge points require it and call :func:`check_receipt`.
"""

from __future__ import annotations

from pydantic import ValidationError
from tgzr.orgs.contract import NoParams
from tgzr.orgs.modules.points.contract import NAMESPACE as POINTS
from tgzr.orgs.modules.points.contract import Receipt
from tgzr.orgs.org.modules import (
    CommandCtx,
    CommandRejected,
    EdgeInfo,
    Module,
    ModuleContext,
    OrgUnreachable,
    QueryCtx,
    SettingsKey,
)

from . import contract
from ._version import __version__
from .contract import BAD_RECEIPT, NOT_READY, ActorsParams, Candidate, PeopleParams, Person, Status

NICE_CLIENT = "tgzr.edge.nice_client"
APP = "tgzr.edge.nice_apps.points"
PERM_READ = "points_client:read"


def edge_requirements(edge: EdgeInfo) -> list[str]:
    """Every member's client gets the points app, at the client's own version (V3-D3)."""
    return [f"{APP}=={edge.client_version}"] if edge.client_name == NICE_CLIENT else []


def _check_choice(ctx: ModuleContext, values) -> None:
    url = str(values.get("url") or "").rstrip("/")
    if not url:
        return
    if url != ctx.org_url and url not in ctx.linked_orgs():
        raise CommandRejected(f"{url} is not linked to this org: link it first (admin UI, Links)")
    try:
        found = POINTS in ctx.org_modules(url)
    except OrgUnreachable as e:
        raise CommandRejected(str(e)) from e
    if not found:
        raise CommandRejected(f"{url} has no {POINTS!r} module: it cannot hold points")


module = Module(
    namespace=contract.NAMESPACE,
    version=__version__,
    publisher="platform",
    org_api=">=3.1,<4",
    description="The org that holds the points this org's apps use, and the receipts it signs",
    permissions={PERM_READ: {"org": "member"}, "points_client:configure": {"org": "admin"}},
    settings=[
        SettingsKey(
            contract.points_org_key,
            title="Points org",
            description="Where the boosts and trust of this org's members are (read on the org root only)",
            read=PERM_READ,
            write="points_client:configure",
            levels="top_level",
            check=_check_choice,
        )
    ],
    edge_requirements=edge_requirements,
)


def chosen(ctx: ModuleContext) -> str:
    return ctx.settings(contract.points_org_key, None).url.rstrip("/")


def points_status(ctx: ModuleContext) -> Status:
    """Whether this org's points org can be used now, and what to do when not."""
    url, own = chosen(ctx), ctx.org_url
    if not url:
        return Status(
            state="not_chosen",
            message="This org uses no points org yet. An org admin can choose one in the settings (Points org).",
            org_url=own,
        )
    names = {**ctx.linked_orgs(), own: "This org"}
    name = names.get(url) or url
    found = Status(state="ready", url=url, name=name, here=url == own, org_url=own)
    if url not in names:
        found.state = "unavailable"
        found.message = f"This org is no longer linked to its points org, {name}. An org admin needs to check the link."
        return found
    try:
        if POINTS not in ctx.org_modules(url):
            found.state = "unavailable"
            found.message = f"{name} no longer holds points. An org admin needs to choose another points org."
    except OrgUnreachable:
        found.state = "unreachable"
        found.message = f"The points org, {name}, does not answer for now. Try again later."
    return found


def check_receipt(ctx: CommandCtx, token: str) -> Receipt:
    """What the calling person paid this org, from the receipt their points org signed. Raises
    ``CommandRejected`` when the points org is not this org's, or the receipt is someone else's."""
    url = chosen(ctx.module)
    if not url:
        raise CommandRejected(points_status(ctx.module).message, reason=NOT_READY)
    try:
        claims = ctx.module.verify_statement(token, org=url, module=POINTS)
        receipt = Receipt.model_validate(claims)
    except OrgUnreachable as e:
        raise CommandRejected(f"The points org does not answer, try again later: {e}", reason=NOT_READY) from e
    except ValidationError as e:
        raise CommandRejected("this is not a receipt", reason=BAD_RECEIPT) from e
    if receipt.owner != ctx.principal.actor:
        raise CommandRejected("this receipt is someone else's", reason=BAD_RECEIPT)
    return receipt


@module.query(contract.status, permission=PERM_READ)
def status(ctx: QueryCtx, params: NoParams) -> Status:
    return points_status(ctx.module)


@module.query(contract.candidates, permission=PERM_READ)
def candidates(ctx: QueryCtx, params: NoParams) -> list[Candidate]:
    """The orgs that can be chosen. One that does not answer is left out."""
    found = []
    for url, name in {ctx.module.org_url: "This org", **ctx.module.linked_orgs()}.items():
        try:
            if url and POINTS in ctx.module.org_modules(url):
                found.append(Candidate(url=url, name=name if url == ctx.module.org_url else f"{name} ({url})"))
        except OrgUnreachable:
            continue
    return found


@module.query(contract.people, permission=PERM_READ)
def people(ctx: QueryCtx, params: PeopleParams) -> dict[str, str]:
    """Who members are in the points org: member id -> ``<issuer>|<subject>`` (those who have signed in)."""
    return ctx.module.member_actors(params.members)


@module.query(contract.members, permission=PERM_READ)
def members(ctx: QueryCtx, params: ActorsParams) -> dict[str, Person]:
    """The other way: which people of the points org are members here (the others are left out)."""
    names = ctx.module.actor_names(params.actors)
    found = ctx.module.actor_members(params.actors)
    return {actor: Person(member=member, name=names.get(actor, "")) for actor, member in found.items()}


__all__ = ["check_receipt", "chosen", "module", "points_status"]

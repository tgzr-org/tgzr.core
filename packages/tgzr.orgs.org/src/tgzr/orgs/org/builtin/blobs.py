"""Built-in ``org`` module: read-only views of the blob store and its links (V3-D79).

``org.blob_store``: the store's backend and settings (never a secret), whether it can be
reached now, and the links' totals per purpose. ``org.blob_links``: the links, filtered and
paged. Both need ``org:blobs:read``. The admin UI's and the Manage app's Blobs pages show them.

Objects no link refers to (orphans) are not listed: that needs a scan of the whole store.
"""

from __future__ import annotations

from typing import Any

from tgzr.orgs.contract import NoParams
from tgzr.orgs.contract.builtins import blobs as contract
from tgzr.orgs.contract.builtins.blobs import (
    BlobLinkRow,
    BlobLinksPage,
    BlobLinksParams,
    BlobPurposeRow,
    BlobStoreInfo,
)
from tgzr.orgs.org.auth import PERM_BLOBS_READ, Principal
from tgzr.orgs.org.blobs import BlobStoreUnavailable
from tgzr.orgs.org.builtin.org_module import module
from tgzr.orgs.org.modules import QueryCtx


def _org(ctx: QueryCtx) -> Any:
    return ctx.module.org


@module.query(contract.blob_store, permission=PERM_BLOBS_READ)
def blob_store_query(ctx: QueryCtx, params: NoParams) -> BlobStoreInfo:
    """The blob store, checked now, and what is linked per purpose."""
    org = _org(ctx)
    store = org.blobs
    if store is None:
        return BlobStoreInfo(backend="none")
    info = BlobStoreInfo(
        backend=store.describe().get("backend", "?"),
        settings={k: v for k, v in store.describe().items() if k != "backend"},
        max_blob_bytes=org.settings.max_blob_bytes,
    )
    try:
        store.check()
        info.reachable = True
    except BlobStoreUnavailable as e:
        info.error = str(e)
    info.links, info.blobs, info.bytes = (org.blob_links.totals()[k] for k in ("links", "blobs", "bytes"))
    declared = org.registry.blob_purposes
    linked = {r["purpose"]: r for r in org.blob_links.summary()}
    for name in sorted(set(declared) | set(linked)):
        p = declared.get(name)
        info.purposes.append(
            BlobPurposeRow(
                purpose=name,
                declared=p is not None,
                write=p.write if p is not None else "",
                read=p.read if p is not None else "",
                **{k: v for k, v in linked.get(name, {}).items() if k != "purpose"},
            )
        )
    return info


@module.query(contract.blob_links, permission=PERM_BLOBS_READ)
def blob_links_query(ctx: QueryCtx, params: BlobLinksParams) -> BlobLinksPage:
    """The blob links, newest first: filtered by purpose and by the start of a sha256 or a
    part of an object."""
    org = _org(ctx)
    total, rows = org.blob_links.page(params.text.strip(), params.purpose, params.offset, params.limit)
    names = _member_names(ctx, [r["uploader"] for r in rows])
    return BlobLinksPage(
        total=total,
        rows=[BlobLinkRow(**r, uploader_name=names.get(r["uploader"], "")) for r in rows],
    )


def _member_names(ctx: QueryCtx, actors: list[str]) -> dict[str, str]:
    """Actors (``<issuer>|<subject>``) that are members -> their display names."""
    members: dict[str, str] = {}
    for actor in set(actors):
        issuer, sep, subject = actor.partition("|")  # an issuer is a URL: the first "|" ends it
        if not sep:
            continue  # "module": linked by a module, not uploaded by someone
        member = ctx.module.member_id(Principal(issuer=issuer, subject=subject, app=""))
        if member is not None:
            members[actor] = member
    names = ctx.module.member_names(members.values())
    return {actor: names[m] for actor, m in members.items() if m in names}

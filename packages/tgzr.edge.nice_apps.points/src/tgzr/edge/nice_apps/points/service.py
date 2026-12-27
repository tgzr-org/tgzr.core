"""The points service: how other apps charge points (V3-D89, wishes.md)::

    from tgzr.edge.nice_apps.points.service import PointsService

    points = app.require(PointsService)                     # at module level

    paid = await points.get().pay(
        "trust", app="wishes", what="Upvote “Dark mode”", minimum=10,
        prepare=lambda amount: prepare_vote(wish, amount),  # blocking: the id of what is paid
        cancel=cancel_vote,                                 # blocking: the payment was refused
    )
    if paid is not None: ...                                # send paid.receipt to your module

Points only leave a wallet after the person agreed in this app's own dialog. The receipt can be
asked for again (``receipt``), so a payment interrupted half way is never lost: keep the
reference before paying, which ``prepare`` is for.
"""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Callable
from dataclasses import dataclass

from tgzr.edge.nice_apps.points.app import app, points_org, read_status, session
from tgzr.edge.nice_client.services import Service, ServicePriority
from tgzr.orgs.modules.points import contract as points
from tgzr.orgs.modules.points_client import contract as client

__all__ = ["DefaultPoints", "Paid", "PointsService"]


@dataclass(frozen=True)
class Paid:
    reference: str
    amount: int
    receipt: str | None  # None: paid, but the receipt did not come: ask again with receipt()


class PointsService(Service):
    """The user's points, and paying with them."""

    @abstractmethod
    def status(self) -> client.Status:
        """Whether this org's points org can be used (blocking); ``message`` says why not."""

    @abstractmethod
    async def pay(
        self,
        kind: str,
        *,
        app: str,
        what: str,
        minimum: int = 1,
        prepare: Callable[[int], str],
        cancel: Callable[[str], None] | None = None,
    ) -> Paid | None:
        """Ask the person how much, then spend it; None when they did not."""

    @abstractmethod
    def receipt(self, reference: str) -> str | None:
        """The receipt of what the user paid this org for ``reference`` (blocking); None: nothing."""

    @abstractmethod
    async def give(self, member: str = "") -> None:
        """Open the dialog that gives points to ``member`` (a member id of this org)."""

    @abstractmethod
    def scores(self, members: list[str]) -> dict[str, dict[str, points.Balance]]:
        """The public points of members of this org, by member id then kind (blocking)."""


class DefaultPoints(PointsService):
    def status(self) -> client.Status:
        return read_status()

    async def pay(
        self,
        kind: str,
        *,
        app: str,
        what: str,
        minimum: int = 1,
        prepare: Callable[[int], str],
        cancel: Callable[[str], None] | None = None,
    ) -> Paid | None:
        from tgzr.edge.nice_apps.points.views import pay_dialog

        return await pay_dialog(kind, app=app, what=what, minimum=minimum, prepare=prepare, cancel=cancel)

    def receipt(self, reference: str) -> str | None:
        org, status = points_org()
        return org.query(points.receipt, {"org": status.org_url, "reference": reference}).token

    async def give(self, member: str = "") -> None:
        from tgzr.edge.nice_apps.points.views import give_dialog

        await give_dialog(member)

    def scores(self, members: list[str]) -> dict[str, dict[str, points.Balance]]:
        if not members:
            return {}
        org, _status = points_org()
        actors = session().query(client.people, {"members": members})
        found = org.query(points.scores, {"people": sorted(set(actors.values()))})
        return {member: found[actor] for member, actor in actors.items() if actor in found}


app.provide(PointsService, DefaultPoints, priority=ServicePriority.DEFAULT)

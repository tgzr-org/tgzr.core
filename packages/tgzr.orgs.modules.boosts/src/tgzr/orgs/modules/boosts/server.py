"""boosts, org side (needs ``tgzr.orgs.modules.boosts[org]``), V3-D89, wishes.md.

No data of its own: it tells the ``points`` module which kinds of points exist, what a gift
becomes and how boosts are earned. Changing a rule changes what comes next, never what people have.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from tgzr.orgs.modules.points.server import Earned, EarningRule, PointKind
from tgzr.orgs.org.modules import Module, ModuleContext, SettingsKey

from . import contract
from ._version import __version__
from .contract import BOOST, DAILY, TRUST, BoostRules


def _rules(ctx: ModuleContext) -> BoostRules:
    return ctx.settings(contract.rules_key, None)


def earn_daily(ctx: ModuleContext, state: dict[str, Any], now: datetime) -> Earned | None:
    """Once a day (UTC): the daily boosts times the days in a row, more on the first day ever."""
    rules, today = _rules(ctx), now.date()
    last = date.fromisoformat(str(state["day"])) if state.get("day") else None
    if last is not None and last >= today:
        return None
    streak = int(state.get("streak", 0)) + 1 if last == today - timedelta(days=1) else 1
    amount = rules.daily * min(streak, rules.longest_streak) + (rules.welcome if last is None else 0)
    return Earned(amount, {"day": today.isoformat(), "streak": streak})


module = Module(
    namespace=contract.NAMESPACE,
    version=__version__,
    publisher="platform",
    org_api=">=3.1,<4",
    requires=("points",),
    description="Boosts, earned by using TGZR and given to others, and the trust they give",
    permissions={"boosts:read": {"org": "member"}, "boosts:configure": {"org": "admin"}},
    settings=[
        SettingsKey(
            contract.rules_key,
            title="Boosts and trust",
            description="How boosts are earned and what they are worth (read on the org root only)",
            read="boosts:read",
            write="boosts:configure",
            levels="top_level",
        )
    ],
    contributes={
        "points.kinds": [
            PointKind(
                BOOST,
                "Boosts",
                icon="rocket_launch",
                description="Earned by using TGZR. Give them to people you want to support: they become their trust.",
                gives=TRUST,
                per=lambda ctx: _rules(ctx).boosts_per_trust,
            ),
            PointKind(
                TRUST,
                "Trust",
                icon="verified",
                description="What the boosts people gave you became. Spend it on what matters to you, or keep it.",
                public=True,
            ),
        ],
        "points.rules": [
            EarningRule(
                DAILY,
                "Daily boosts",
                kind=BOOST,
                description="Each day you use TGZR, more with each day in a row.",
                earn=earn_daily,
            )
        ],
    },
)

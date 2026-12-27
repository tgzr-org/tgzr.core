"""boosts, org side (needs ``tgzr.orgs.modules.boosts[org]``), V3-D89, wishes.md.

No data of its own: it tells the ``points`` module which kinds of points exist, what a gift
becomes and how boosts are earned. Changing a rule changes what comes next, never what people have.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from tgzr.orgs.modules.points.server import Bonus, Earned, EarningRule, PointKind
from tgzr.orgs.org.modules import Module, ModuleContext, SettingsKey

from . import contract
from ._version import __version__
from .contract import BOOST, DAILY, TRUST, BoostRules


def _rules(ctx: ModuleContext) -> BoostRules:
    return ctx.settings(contract.rules_key, None)


def _last_day(state: dict[str, Any]) -> date | None:
    return date.fromisoformat(str(state["day"])) if state.get("day") else None


def _streak(state: dict[str, Any], today: date) -> int:
    """The days in a row, today included."""
    last, streak = _last_day(state), int(state.get("streak", 0))
    if last is not None and last >= today:
        return streak
    return streak + 1 if last == today - timedelta(days=1) else 1


def daily_bonus(ctx: ModuleContext, state: dict[str, Any], now: datetime) -> Bonus:
    rules = _rules(ctx)
    days = min(_streak(state, now.date()), rules.longest_streak)
    return Bonus(
        rules.daily,
        days,
        "streak bonus",
        most=rules.longest_streak,
        help=(
            "The days in a row you used TGZR, weekends included. Each one multiplies your daily boosts, "
            f"up to {rules.longest_streak} times. Miss a day and it starts again at 1. "
            "Days change at midnight, UTC."
        ),
    )


def earn_daily(ctx: ModuleContext, state: dict[str, Any], now: datetime) -> Earned | None:
    """Once a day (UTC): the daily boosts times the days in a row, more on the first day ever."""
    rules, today = _rules(ctx), now.date()
    last = _last_day(state)
    if last is not None and last >= today:
        return None
    streak = _streak(state, today)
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
                verb="Boost",
                past="Boosted",
            ),
            PointKind(
                TRUST,
                "Trust",
                icon="verified",
                description="What the boosts people gave you became. Spend it on what matters to you, or keep it.",
                public=True,
                verb="Trust",
                past="Trusted",
            ),
        ],
        "points.rules": [
            EarningRule(
                DAILY,
                "Daily boosts",
                kind=BOOST,
                description="Each day you use TGZR, more with each day in a row.",
                earn=earn_daily,
                bonus=daily_bonus,
            )
        ],
    },
)

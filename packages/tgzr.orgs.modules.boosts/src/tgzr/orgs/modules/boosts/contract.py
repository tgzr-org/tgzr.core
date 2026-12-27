"""boosts: contract (V3-D89). Importable without the org.

Two kinds of points (``tgzr.orgs.modules.points``): **boosts**, earned by using TGZR, and
**trust**, what a person gets from the boosts others give them. The amounts are the settings key
``boosts.rules``, read on the points org's root.
"""

from __future__ import annotations

from pydantic import BaseModel, Field
from tgzr.orgs.contract import SettingsKeyRef

NAMESPACE = "boosts"
BOOST, TRUST = "boost", "trust"
DAILY = "boosts.daily"


class BoostRules(BaseModel):
    """How boosts are earned and what they are worth, for everyone using this points org."""

    daily: int = Field(default=10, ge=0, le=100_000, description="Boosts for a day of use, times the days in a row")
    longest_streak: int = Field(
        default=20, ge=1, le=3650, description="Days in a row that still add to the daily boosts"
    )
    welcome: int = Field(default=100, ge=0, le=1_000_000, description="Boosts added to a person's first day")
    boosts_per_trust: int = Field(default=5, ge=1, le=100_000, description="Boosts received that make one trust")


rules_key = SettingsKeyRef[BoostRules]("boosts.rules")

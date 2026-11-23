"""Settings, read from the environment and a ``.env`` file (prefix ``TGZR_REACTOR_``).

:class:`ReactorSettings` gives the ones every reactor needs (``ORG_URL``,
``CLIENT_ID``, ``CLIENT_SECRET``, ``STATE_FILE``, ``DEAD_LETTER_FILE``,
``START``...); these are the example rules' own.
"""

from __future__ import annotations

from pydantic import Field
from tgzr.orgs.reactors.sdk import ReactorSettings


class Settings(ReactorSettings):
    # Rule 1 (onboarding) creates its task entities under this entity (a
    # ``project`` id). Required: without it every command refuses to start and
    # names TGZR_REACTOR_ONBOARDING_PROJECT.
    onboarding_project: str = Field(min_length=1)
    # Rule 2 (auto-assign triage) is off unless this is set.
    triage_assignee_id: str | None = None
    onboarding_title: str = "Onboard {name}"

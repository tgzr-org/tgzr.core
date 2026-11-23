"""Settings, read from the environment and a ``.env`` file (prefix ``TGZR_REACTOR_``).

:class:`ReactorSettings` gives the ones every reactor needs (``ORG_URL``,
``CLIENT_ID``, ``CLIENT_SECRET``, ``STATE_FILE``, ``DEAD_LETTER_FILE``,
``START``...); these are the example rules' own.
"""

from __future__ import annotations

from tgzr.orgs.reactors.sdk import ReactorSettings


class Settings(ReactorSettings):
    # Rule 2 (auto-assign triage) is off unless this is set.
    triage_assignee_id: str | None = None
    onboarding_title: str = "Onboard {name}"

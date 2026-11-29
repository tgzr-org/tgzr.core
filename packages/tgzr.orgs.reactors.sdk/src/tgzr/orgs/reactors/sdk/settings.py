"""``ReactorSettings``: what every reactor needs, from the environment and a
``.env`` file (prefix ``TGZR_REACTOR_``). Subclass it for your rules' settings::

    class Settings(ReactorSettings):
        triage_assignee_id: str | None = None      # TGZR_REACTOR_TRIAGE_ASSIGNEE_ID

A reactor is a **service principal** (identity.md, V3-D12): the org's admin
registers it with ``tgzr.orgs.org services create <name>`` and gives it a role;
the reactor authenticates with the identity provider client id and secret it
got (OAuth client credentials). :meth:`ReactorSettings.token_source` builds the
token source, and refuses clearly when the credentials are missing.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from tgzr.orgs.connect import ClientCredentials, TokenSource

__all__ = ["MissingCredentials", "ReactorSettings"]


class MissingCredentials(Exception):
    """The reactor has no client credentials to authenticate with."""


class ReactorSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TGZR_REACTOR_", env_file=".env", extra="ignore")

    org_url: str
    # The service's identity provider client (from 'tgzr.orgs.org services create').
    client_id: str | None = None
    # SecretStr keeps the secret out of reprs and logs.
    client_secret: SecretStr | None = None
    # Optional overrides. By default the issuer and audience come from the org's /info,
    # and the token endpoint from the issuer's discovery document.
    token_url: str | None = None
    issuer: str | None = None
    audience: str | None = None
    scope: str | None = None
    # The checkpoint: the last handled position, and the org it belongs to.
    state_file: Path = Path("reactor-state.json")
    # Events whose rule kept failing, parked to be listed and retried by an admin.
    dead_letter_file: Path = Path("reactor-dead-letters.json")
    # Only used when there is no state file yet: only new events, or the whole log.
    start: Literal["head", "beginning"] = "head"
    # A failing rule is tried this many times (with backoff) before its event is parked.
    # The reactor's declared name in the org ('tgzr.orgs.org reactors declare'): with it, the
    # reactor posts a heartbeat (its position and version) every heartbeat_seconds.
    name: str | None = None
    reactor_version: str = ""
    heartbeat_seconds: float = 30.0
    # Set by a supervisor (V3-D55): the file it keeps a fresh service token in. Then no
    # client credentials are needed (and none ever reach the reactor).
    token_file: Path | None = None
    max_attempts: int = 5
    backoff_start: float = 1.0
    backoff_max: float = 60.0

    def token_source(self) -> TokenSource:
        """Client credentials for the org (``ClientCredentials``), refreshed before expiry.

        Raises :class:`MissingCredentials` naming the variables to set."""
        if self.token_file is not None:
            from tgzr.orgs.connect import FileTokens

            return FileTokens(self.token_file)
        if os.environ.get("TGZR_REACTOR_API_TOKEN"):
            raise MissingCredentials(
                "TGZR_REACTOR_API_TOKEN is no longer used: org API tokens were removed (V3-D12). "
                "Ask the org admin for a service ('tgzr.orgs.org services create <name>') and set "
                "TGZR_REACTOR_CLIENT_ID and TGZR_REACTOR_CLIENT_SECRET instead"
            )
        secret = self.client_secret.get_secret_value() if self.client_secret is not None else ""
        missing = [
            name
            for name, value in (("TGZR_REACTOR_CLIENT_ID", self.client_id), ("TGZR_REACTOR_CLIENT_SECRET", secret))
            if not value
        ]
        if missing or self.client_id is None:
            raise MissingCredentials(
                f"no client credentials: set {' and '.join(missing)} (in .env or the environment). "
                "A reactor is a service of the org: the org admin registers it with "
                "'tgzr.orgs.org services create <name>' and gives you its client id and secret"
            )
        if self.token_url or self.issuer:
            return ClientCredentials(
                self.client_id,
                secret,
                token_url=self.token_url,
                issuer=self.issuer,
                audience=self.audience,
                scope=self.scope,
            )
        tokens = ClientCredentials.for_org(self.org_url, self.client_id, secret, scope=self.scope)
        if self.audience:
            tokens.audience = self.audience
        return tokens

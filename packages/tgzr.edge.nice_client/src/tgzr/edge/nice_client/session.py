"""The client's connection to its one org: an ``OrgSession`` (client API 3).

Tokens come from the agent's broker (``BrokerTokenSource``, identity.md
"Desktop token broker"); the client never refreshes tokens itself and never
reads the keyring. Signing in and out is asked of the agent, which opens the
system browser once for every client of the org.

``app.context.session`` is a :class:`ClientSession`: an
:class:`tgzr.orgs.connect.OrgSession` with typed ``command`` / ``query`` from
module contracts::

    from tgzr.orgs.contract.builtins import entities

    rows = app.context.session.query(entities.children, {"parent_id": None})

``run_query`` and ``run_command`` (client API 2) remain as shims that warn,
until client API 4.
"""

from __future__ import annotations

import logging
import re
import threading
import warnings
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar

import httpx
from tgzr.orgs.connect import OrgSession, TokenSource
from tgzr.orgs.contract import ProblemError

__all__ = [
    "ClientSession",
    "NotAMember",
    "NotSignedIn",
    "OrgUnavailable",
    "Profile",
    "QueryFailed",
    "translate",
]

log = logging.getLogger("tgzr.edge.nice_client.session")
T = TypeVar("T")


class NotSignedIn(Exception):
    """No session for this org on this computer (sign in through the agent)."""


class OrgUnavailable(Exception):
    """The org could not be reached or answered with an error."""


class NotAMember(OrgUnavailable):
    """The org accepted the token but has no active membership for this user."""


class QueryFailed(Exception):
    """The org refused the query or command (invalid input, denied, conflict...).
    ``problem`` is the org's problem document."""

    def __init__(self, message: str, problem: Any = None) -> None:
        super().__init__(message)
        self.problem = problem


def translate(e: Exception) -> Exception:
    """The client's exception for an error of the org API or of the broker."""
    if isinstance(e, ProblemError):
        if e.status == 401:
            return NotSignedIn(str(e))
        if e.status == 403 and e.code == "membership_required":
            return NotAMember(str(e))
        if e.status >= 500 and e.status != 503:
            return OrgUnavailable(f"{e.status}: {e}")
        if e.status == 503:
            return OrgUnavailable(str(e))
        return QueryFailed(str(e), e.problem)
    if isinstance(e, httpx.TransportError):
        return OrgUnavailable(f"the org cannot be reached ({type(e).__name__})")
    status = getattr(e, "status", None)
    if type(e).__name__ == "AgentError":  # the broker: no session, or the agent is gone
        if status in (401, 403, 404, 409):
            return NotSignedIn(str(e))
        return OrgUnavailable(f"the TGZR agent: {e}")
    return e


@dataclass(frozen=True)
class Profile:
    """Who the user is on the org (``GET /me``)."""

    subject: str = ""
    issuer: str = ""
    roles: tuple[str, ...] = ()
    groups: tuple[str, ...] = ()
    permissions: tuple[str, ...] = ()
    name: str = ""
    display_name_: str = ""  # the org's display_name; see display_name
    preferred_username: str = ""
    picture: str | None = None
    member: str | None = None  # the member id (orgs from 0.341 on)

    @property
    def display_name(self) -> str:
        """The org's ``display_name``; an older org (no profile in ``/me``) gives the subject's tail."""
        return self.display_name_ or (self.subject.split("|")[-1] if self.subject else "")

    @classmethod
    def from_me(cls, me: dict[str, Any]) -> Profile:
        return cls(
            subject=str(me.get("subject", "")),
            issuer=str(me.get("issuer", "")),
            roles=tuple(me.get("roles", ())),
            groups=tuple(me.get("groups", ())),
            permissions=tuple(me.get("permissions", ())),
            name=str(me.get("name") or ""),
            display_name_=str(me.get("display_name") or ""),
            preferred_username=str(me.get("preferred_username") or ""),
            picture=me.get("picture") or None,
            member=me.get("member") or None,
        )


_QUERY_PATH = re.compile(r"^/queries/(?P<ns>[^/]+)/(?P<name>[^/]+)$")
_COMMAND_PATH = re.compile(r"^/aggregates/(?P<type>[^/]+)(/[^/]+)?/commands/(?P<name>[^/]+)$")


class ClientSession(OrgSession):
    """The client's ``OrgSession``. ``agent``: a ``ClientAgent`` to sign in and
    out through (None in tests and outside the desktop)."""

    def __init__(
        self, org_url: str, tokens: TokenSource, http: httpx.Client | None = None, *, agent: Any = None, **kw: Any
    ) -> None:
        super().__init__(org_url, tokens, http, **kw)
        self.agent = agent
        self._me: dict[str, Any] | None = None
        self._lock = threading.Lock()
        # Called with True / False when the signed-in state changes (the SSE push follows it).
        self.on_change: Callable[[bool], None] | None = None
        self._signed_in: bool | None = None

    # -- state ---------------------------------------------------------------------------

    def call(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        """``fn(*args)`` with the client's exceptions (see :func:`translate`)."""
        try:
            result = fn(*args, **kwargs)
        except Exception as e:  # noqa: BLE001
            mapped = translate(e)
            if isinstance(mapped, NotSignedIn):
                self._set_signed_in(False)
            if mapped is e:
                raise
            raise mapped from e
        return result

    def _set_signed_in(self, value: bool) -> None:
        changed = self._signed_in is not None and self._signed_in != value
        first = self._signed_in is None
        self._signed_in = value
        if not value:
            self._me = None
        if (changed or (first and value)) and self.on_change is not None:
            try:
                self.on_change(value)
            except Exception:  # noqa: BLE001
                log.exception("on_change failed")

    def signed_in(self) -> bool:
        """Whether the broker has a session for this org (asks it once per call)."""
        try:
            self.call(self.tokens.access_token)
        except (NotSignedIn, OrgUnavailable):
            self._set_signed_in(False)
            return False
        self._set_signed_in(True)
        return True

    def sign_in(self) -> None:
        """Ask the agent to sign in (opens the system browser; blocking)."""
        if self.agent is None:
            raise OrgUnavailable("signing in needs the TGZR agent: start TGZR, or run `tgzr signin <org>`")
        self.call(self.agent.sign_in)
        self._set_signed_in(True)

    def sign_out(self) -> None:
        if self.agent is not None:
            self.call(self.agent.sign_out)
        self._set_signed_in(False)

    # -- org reads -------------------------------------------------------------------------

    def me_cached(self) -> dict[str, Any]:
        if self._me is None:
            self._me = self.call(self.me)
        return self._me

    def profile(self) -> Profile:
        return Profile.from_me(self.me_cached())

    def subject(self) -> str:
        return str(self.me_cached().get("subject", ""))

    def org_info(self) -> dict[str, Any]:
        return self.call(self.info)

    def modules(self) -> list[dict[str, Any]]:
        return self.call(lambda: self._request("GET", "/modules", safe_to_retry=True).json())

    def module(self, namespace: str) -> dict[str, Any] | None:
        try:
            return self.call(lambda: self._request("GET", f"/modules/{namespace}", safe_to_retry=True).json())
        except QueryFailed as e:
            if getattr(e.problem, "status", 0) == 404:
                return None
            raise

    def module_page(self, namespace: str, name: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        return self.call(self.page, namespace, name, params)

    def q(self, ref: Any, params: Any = None, **kw: Any) -> Any:
        """``query`` with the client's exceptions."""
        return self.call(self.query, ref, params, **kw)

    def c(self, ref: Any, payload: Any = None, **kw: Any) -> Any:
        """``command`` with the client's exceptions."""
        return self.call(self.command, ref, payload, **kw)

    # -- client API 2 shims ----------------------------------------------------------------

    def run_query(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """Deprecated (client API 3): use ``query(ref_or_name, params)``."""
        warnings.warn(
            "ClientSession.run_query is deprecated: use session.query(<QueryRef or 'ns.name'>, params)",
            DeprecationWarning,
            stacklevel=2,
        )
        m = _QUERY_PATH.match(path)
        name = f"{m['ns']}.{m['name']}" if m else path
        return self.q(name, params or {})

    def run_command(self, path: str, payload: dict[str, Any], aggregate_id: str | None = None) -> Any:
        """Deprecated (client API 3): use ``command(ref_or_name, payload, aggregate_id=...)``."""
        warnings.warn(
            "ClientSession.run_command is deprecated: use session.command(<CommandRef or 'Type.name'>, payload)",
            DeprecationWarning,
            stacklevel=2,
        )
        m = _COMMAND_PATH.match(path)
        name = f"{m['type']}.{m['name']}" if m else path
        result = self.c(name, payload, aggregate_id=aggregate_id)
        return result.model_dump() if hasattr(result, "model_dump") else result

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

There are no roles (client API 4.0, V3-D84): ``session.groups()`` and
``session.relations()`` (the user's relations on ``org:self``) come from ``/me``.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar

import httpx
from tgzr.orgs.connect import OrgSession, TokenSource
from tgzr.orgs.contract import ProblemError
from tgzr.orgs.contract.builtins import org as org_contract

__all__ = [
    "AnotherPerson",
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


class AnotherPerson(NotSignedIn):
    """Somebody else signed in to this org: this client was the other person's, and starts again."""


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
        if getattr(e, "code", "") == "signed_in_as_another":
            return AnotherPerson(str(e))
        if status in (401, 403, 404, 409):
            return NotSignedIn(str(e))
        return OrgUnavailable(f"the TGZR agent: {e}")
    return e


@dataclass(frozen=True)
class Profile:
    """Who the user is on the org (``GET /me``)."""

    subject: str = ""
    issuer: str = ""
    groups: tuple[str, ...] = ()  # direct and nested
    relations: tuple[str, ...] = ()  # on org:self: member, admin, storage:manager...
    permissions: tuple[str, ...] = ()  # what those relations grant on org:self
    name: str = ""
    display_name: str = ""  # the org's: name, else the email's local part, else the subject
    preferred_username: str = ""
    picture: str | None = None
    member: str | None = None  # the member id; None when the user is not a member

    @classmethod
    def from_me(cls, me: dict[str, Any]) -> Profile:
        return cls(
            subject=str(me["subject"]),
            issuer=str(me["issuer"]),
            groups=tuple(me.get("groups", ())),
            relations=tuple(me.get("relations", ())),
            permissions=tuple(me.get("permissions", ())),
            name=str(me.get("name") or ""),
            display_name=str(me["display_name"]),
            preferred_username=str(me.get("preferred_username") or ""),
            picture=me.get("picture") or None,
            member=me["member"] or None,
        )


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
        self.another_person = False  # somebody else signed in: this client is about to start again

    # -- state ---------------------------------------------------------------------------

    def call(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        """``fn(*args)`` with the client's exceptions (see :func:`translate`)."""
        try:
            result = fn(*args, **kwargs)
        except Exception as e:  # noqa: BLE001
            mapped = translate(e)
            if isinstance(mapped, NotSignedIn):
                self.another_person = self.another_person or isinstance(mapped, AnotherPerson)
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
        self._me = None
        self.call(self.tokens.access_token)  # AnotherPerson: somebody else signed in
        self._set_signed_in(True)

    def cancel_sign_in(self) -> None:
        """Stop the agent waiting for this org's browser sign-in (its :meth:`sign_in` then fails)."""
        if self.agent is not None:
            self.call(self.agent.cancel_sign_in)

    def sign_out(self) -> None:
        if self.agent is not None:
            self.call(self.agent.sign_out)
        self._set_signed_in(False)

    # -- org reads -------------------------------------------------------------------------

    def me_cached(self) -> dict[str, Any]:
        if self._me is None:
            self._me = self.call(self.me)
        return self._me

    @property
    def me_known(self) -> dict[str, Any] | None:
        """:meth:`me_cached` without asking the org: None when it was not read since the sign-in.
        Another object at each sign-in: what belongs to a person is kept with it."""
        return self._me

    def profile(self) -> Profile:
        return Profile.from_me(self.me_cached())

    def set_display_name(self, name: str) -> None:
        """What everyone sees the user as in this org (V3-D89); empty: their sign-in's name."""
        me = self.me_cached()
        if not me.get("member"):
            raise QueryFailed("only the members of the org have a name in it")
        done = self.c(org_contract.set_display_name, {"name": name}, aggregate_id=me["member"])
        # `/me` does not wait for the change: a query does.
        self.q(org_contract.lookup, {"ids": [f"member:{me['member']}"]}, min_position=done.position)
        me.update(self.call(self.me))  # in place: it is the same sign-in

    def subject(self) -> str:
        return str(self.me_cached().get("subject", ""))

    def groups(self) -> tuple[str, ...]:
        """The user's groups, direct and nested (client API 4.0)."""
        return self.profile().groups

    def relations(self) -> tuple[str, ...]:
        """The user's relations on ``org:self``, built-in and module ones (client API 4.0)."""
        return self.profile().relations

    def public_info(self) -> dict[str, Any]:
        """The org's ``GET /info`` without a token: it answers before anyone signs in."""

        def read() -> dict[str, Any]:
            response = self.http.get(f"{self.org_url}/info")
            try:
                info = response.json() if response.is_success else None
            except ValueError:
                info = None
            if not isinstance(info, dict):  # a proxy's page, an org starting...
                raise OrgUnavailable(f"no org answers at {self.org_url} (HTTP {response.status_code})")
            return info

        return self.call(read)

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

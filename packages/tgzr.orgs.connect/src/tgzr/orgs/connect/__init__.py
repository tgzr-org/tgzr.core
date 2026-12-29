"""Client side of a tgzr org: sign-in, token sources and the generic ``OrgSession``.

- :class:`OrgSession` (api.md): ``command``, ``query``, ``page``, ``events``
  (paging), ``stream`` (SSE, resumable), ``info``, ``me``. Errors are
  :class:`~tgzr.orgs.contract.ProblemError`. Typed calls come from module
  contracts (``CommandRef`` / ``QueryRef``, V3-D10).
- Token sources (:class:`TokenSource`): :class:`OrgConnection` (a person,
  PKCE sign-in + refresh, tokens in the OS keyring), :class:`ClientCredentials`
  (a service, V3-D12), :class:`StaticToken` (tests, tools). The desktop token
  broker (V3-D14) is milestone M4.
- :func:`idempotency_key_for`: deterministic idempotency keys for reactors and agents.

Usage::

    from tgzr.orgs.connect import ClientCredentials, OrgSession, idempotency_key_for
    from acme_tickets import contract

    tokens = ClientCredentials.for_org(url, client_id, client_secret)
    with OrgSession(url, tokens) as session:
        session.command(contract.close_ticket, {}, aggregate_id=tid,
                        idempotency_key=idempotency_key_for("closer", event.event_id))
        rows = session.query(contract.open_tickets, contract.TicketFilter())
"""

from ._version import __version__
from .session import (
    ACCESS_REVOKED_EVENT,
    TOKEN_EXPIRED_EVENT,
    AccessRevoked,
    EventStream,
    OrgSession,
    QueryResult,
    idempotency_key_for,
)
from .signin import (
    KeyringTokenStore,
    LoginError,
    MemoryTokenStore,
    OrgConnection,
    SignInCancelled,
    SignInTab,
    Tokens,
    TokenStore,
    discover,
    native_login,
    pkce_pair,
    token_request,
)
from .sse import SseComment, SseEvent, iter_sse
from .tokens import ClientCredentials, FileTokens, StaticToken, TokenSource, person_of

__all__ = [
    "ACCESS_REVOKED_EVENT",
    "TOKEN_EXPIRED_EVENT",
    "AccessRevoked",
    "ClientCredentials",
    "EventStream",
    "FileTokens",
    "KeyringTokenStore",
    "LoginError",
    "MemoryTokenStore",
    "OrgConnection",
    "OrgSession",
    "QueryResult",
    "SignInCancelled",
    "SignInTab",
    "SseComment",
    "SseEvent",
    "StaticToken",
    "TokenSource",
    "TokenStore",
    "Tokens",
    "__version__",
    "discover",
    "idempotency_key_for",
    "iter_sse",
    "native_login",
    "person_of",
    "pkce_pair",
    "token_request",
]

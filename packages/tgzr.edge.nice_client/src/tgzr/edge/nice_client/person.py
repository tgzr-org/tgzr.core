"""One client process belongs to one person: whoever was signed in when it started.

People may share a home (one computer account, one tgzr folder). The apps keep what they read in
their own variables, and their files in the person's folder (:meth:`ClientRuntime.apps_dir`): once
somebody else signs in, nothing here can be trusted to be theirs. So the client never uses another
person's token (:class:`PersonTokens`), and asks the agent to start it again, for them.
"""

from __future__ import annotations

from collections.abc import Callable

from tgzr.edge.nice_client.session import AnotherPerson
from tgzr.orgs.connect import TokenSource, person_of

__all__ = ["PersonTokens"]


class PersonTokens:
    """The tokens of ``source`` while they are ``person``'s (None: nobody was signed in when the
    client started). One of anybody else is refused with
    :class:`~tgzr.edge.nice_client.session.AnotherPerson`, after ``on_another`` was called."""

    def __init__(self, source: TokenSource, person: str | None, on_another: Callable[[], None]) -> None:
        self.source = source
        self.person = person
        self.on_another = on_another

    def access_token(self) -> str:
        token = self.source.access_token()
        if person_of(token) != self.person:
            self.on_another()
            raise AnotherPerson("somebody else is signed in now: TGZR opens again for them")
        return token

    def invalidate(self) -> None:
        self.source.invalidate()

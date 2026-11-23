"""``tgzr.orgs.reactors.example check``, ``run`` and ``dead-letters``."""

from __future__ import annotations

from collections.abc import Iterable

from tgzr.orgs.reactors.example.config import Settings
from tgzr.orgs.reactors.sdk import Reactor
from tgzr.orgs.reactors.sdk.cli import reactor_main


def load_reactor() -> Reactor[Settings]:
    from tgzr.orgs.reactors.example.rules import reactor

    return reactor


def notes(settings: Settings) -> Iterable[str]:
    if not settings.triage_assignee_id:
        yield "TRIAGE_ASSIGNEE_ID is not set: the triage rule skips every task"


def main(argv: list[str] | None = None) -> None:
    reactor_main(load_reactor, Settings, prog="tgzr.orgs.reactors.example", argv=argv, notes=notes, description=__doc__)


if __name__ == "__main__":
    main()

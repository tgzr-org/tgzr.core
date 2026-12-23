"""A reactor's command line: ``check``, ``run`` and ``dead-letters``.

A reactor package gives its rules and settings, and gets the commands::

    # my_reactor/cli.py, the target of [project.scripts] "my-reactor" = "my_reactor.cli:main"
    from tgzr.orgs.reactors.sdk.cli import reactor_main

    from my_reactor.config import Settings

    def main(argv: list[str] | None = None) -> None:
        reactor_main(load_reactor, Settings, prog="my-reactor", argv=argv)

    def load_reactor():
        from my_reactor.rules import reactor
        return reactor

- ``check`` asks the org who the reactor is (its client credentials), and
  reports the permissions the rules need and the event types no installed
  module emits.
- ``run`` handles events until SIGINT or SIGTERM, and exits 1 on a
  :class:`~tgzr.orgs.reactors.sdk.Fatal` error.
- ``dead-letters list`` shows the parked events; ``dead-letters retry
  [EVENT_ID...]`` runs their rules again (all of them without ids);
  ``dead-letters drop EVENT_ID...`` forgets them.
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
from collections.abc import Callable, Iterable
from typing import Any

from pydantic import ValidationError
from tgzr.orgs.connect import OrgSession
from tgzr.orgs.reactors.sdk.dead_letters import DeadLetters
from tgzr.orgs.reactors.sdk.reactor import Fatal, Reactor, S, grants
from tgzr.orgs.reactors.sdk.settings import ReactorSettings

Notes = Callable[[S], Iterable[str]]


def load_settings(settings_cls: type[S]) -> S:
    """The settings from the environment and ``.env``, or exit with the missing variables."""
    try:
        return settings_cls()  # type: ignore[call-arg]
    except ValidationError as e:
        prefix = settings_cls.model_config.get("env_prefix", "")
        missing = ", ".join(prefix + str(err["loc"][0]).upper() for err in e.errors())
        sys.exit(f"configuration: set {missing} (in .env or the environment)")


def _emitted_event_types(session: OrgSession) -> set[str]:
    """Every event type the org's installed modules emit (``GET /modules``)."""
    r = session.http.get(
        f"{session.org_url}/modules", headers={"Authorization": f"Bearer {session.tokens.access_token()}"}
    )
    r.raise_for_status()
    modules: list[dict[str, Any]] = r.json()
    return {t for m in modules for a in m.get("aggregates", []) for t in a.get("event_types", [])}


def check(reactor: Reactor[S], settings: S, session: OrgSession | None = None, notes: Notes[S] | None = None) -> bool:
    """Who the org says we are, and whether we can do what the rules need.

    ``notes(settings)`` gives extra lines to print (e.g. a rule turned off by
    its settings); they do not change the result."""
    try:
        s = session or reactor.session_for(settings)
        runner = reactor.runner(settings, s)
    except Fatal as e:
        print(f"FAIL  {e}")
        return False
    me = runner.me
    print(f"org     {settings.org_url}")
    print(f"actor   {runner.actor}  ({me.get('kind', '?')})")
    print(f"groups  {', '.join(me.get('groups', [])) or '-'}")
    print(f"org     {', '.join(me.get('relations', [])) or '-'}  (relations on org:self)")
    ok = True
    for permission, rules in sorted(reactor.needs().items()):
        has = grants(me.get("permissions", []), permission)
        ok &= has
        print(f"{'ok' if has else 'MISSING':<7}  {permission:<16} for {', '.join(rules)}")
    emitted = _emitted_event_types(s)
    for t in reactor.event_types:
        if t not in emitted:
            ok = False
            print(f"MISSING  event type {t}: no installed module emits it")
    parked = len(runner.dead_letters)
    if parked:
        print(f"note    {parked} dead letter(s) in {settings.dead_letter_file}: see 'dead-letters list'")
    for note in notes(settings) if notes else ():
        print(f"note    {note}")
    print("ready" if ok else "not ready")
    return ok


def dead_letters_list(settings: ReactorSettings) -> int:
    """Print the parked events. Returns how many there are."""
    letters = DeadLetters(settings.dead_letter_file, settings.org_url).entries()
    for d in letters:
        e = d.event
        print(f"{e.event_id}  @{e.position}  {e.event_type:<32} {d.rule:<20} x{d.attempts}  {d.error}")
    print(f"{len(letters)} dead letter(s) in {settings.dead_letter_file}")
    return len(letters)


def dead_letters_retry(
    reactor: Reactor[S], settings: S, event_ids: list[str] | None = None, session: OrgSession | None = None
) -> tuple[int, int]:
    """Run the parked rules again (all, or those of ``event_ids``).
    Returns (succeeded, still failing)."""
    s = session or reactor.session_for(settings)
    runner = reactor.runner(settings, s)
    ok = failed = 0
    for letter in runner.dead_letters.select(event_ids):
        if runner.retry(letter):
            ok += 1
            print(f"ok      {letter.event.event_id} {letter.rule}")
        else:
            failed += 1
            print(f"FAILED  {letter.event.event_id} {letter.rule}: still failing")
    return ok, failed


def dead_letters_drop(settings: ReactorSettings, event_ids: list[str]) -> int:
    """Forget the parked events of ``event_ids``. Returns how many were dropped."""
    letters = DeadLetters(settings.dead_letter_file, settings.org_url)
    selected = letters.select(event_ids)
    for d in selected:
        letters.remove(d)
        print(f"dropped {d.event.event_id} {d.rule}")
    return len(selected)


def reactor_main(
    load_reactor: Callable[[], Reactor[S]],
    settings_cls: type[S],
    *,
    prog: str,
    argv: list[str] | None = None,
    notes: Notes[S] | None = None,
    description: str | None = None,
) -> None:
    """Parse ``check`` / ``run`` / ``dead-letters`` (and ``-v``), then run it.
    ``load_reactor`` is called after logging is set up, so importing the rules can log."""
    parser = argparse.ArgumentParser(prog=prog, description=description)
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="check the credentials, the permissions and the org's modules")
    sub.add_parser("run", help="process events until interrupted")
    dl = sub.add_parser("dead-letters", help="list, retry or drop the parked events").add_subparsers(
        dest="action", required=True
    )
    dl.add_parser("list", help="show the parked events")
    retry = dl.add_parser("retry", help="run the parked rules again (all of them without ids)")
    retry.add_argument("event_ids", nargs="*")
    drop = dl.add_parser("drop", help="forget parked events")
    drop.add_argument("event_ids", nargs="+")
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)

    reactor = load_reactor()
    settings = load_settings(settings_cls)
    try:
        if args.command == "check":
            sys.exit(0 if check(reactor, settings, notes=notes) else 1)
        if args.command == "dead-letters":
            if args.action == "list":
                dead_letters_list(settings)
            elif args.action == "retry":
                _, failed = dead_letters_retry(reactor, settings, args.event_ids or None)
                sys.exit(1 if failed else 0)
            else:
                dead_letters_drop(settings, args.event_ids)
            return

        stop = threading.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: stop.set())
        reactor.run(settings, stop=stop)
    except (Fatal, ValueError) as e:
        logging.getLogger(prog).error("%s", e)
        sys.exit(1)

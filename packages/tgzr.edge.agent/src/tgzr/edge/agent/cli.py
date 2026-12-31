"""The ``tgzr`` command (agent part).

``tgzr.edge.desktop_common`` owns the ``tgzr`` command and hands these
sub-commands to :func:`main`; this package keeps the ``tgzr-agent`` script.

::

    tgzr [--home-dir PATH] agent                         # run the agent
    tgzr signin --org URL | signout --org URL
    tgzr managed-by [ORG|none] | approve URL [--name NAME]
    tgzr reactors enroll|forget|supervise --org URL
    tgzr envs list | gc [--budget-gb N] [--dry-run] | pin HASH | unpin HASH
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from tgzr.edge.home_manager import home_dir_from

from .client import AgentClient, AgentError

__all__ = ["commands", "main", "parser"]


def parser() -> argparse.ArgumentParser:
    """The agent commands' parser (``tgzr <command> --help`` shows each one's options)."""
    p = argparse.ArgumentParser(prog="tgzr", description="TGZR: the local agent's commands")
    p.add_argument("--home-dir", help="the home dir (default: TGZR_HOME, else the user's default home)")
    sub = p.add_subparsers(dest="command", required=True)
    agent = sub.add_parser("agent", help="run the agent (one per user session)")
    agent.add_argument("--port", type=int, default=0, help="listen on this port (default: a free one)")
    managed = sub.add_parser(
        "managed-by", help="the org whose publisher policy this home follows (V3-D26): show it, or set it"
    )
    managed.add_argument("org", nargs="?", help="the org's URL, or 'none' for an unmanaged home")
    approve = sub.add_parser("approve", help="accept a package publisher on this unmanaged home (once)")
    approve.add_argument("url", help="the publisher's index URL")
    approve.add_argument("--name", default="", help="the publisher's name")
    for name in ("signin", "signout"):
        what = "sign in to an org (the agent keeps the tokens)" if name == "signin" else "sign out of an org"
        sp = sub.add_parser(name, help=what)
        sp.add_argument("--org", required=True, help="the org's URL")
    rx = sub.add_parser("reactors", help="run the org's reactors declared placement: lan on this machine (V3-D55)")
    rs = rx.add_subparsers(dest="reactors_command", required=True)
    enroll = rs.add_parser("enroll", help="enroll this machine as a reactor host (needs org:self#reactor_host)")
    enroll.add_argument("--org", required=True, help="the org's URL (you must be signed in: tgzr signin)")
    enroll.add_argument("--name", required=True, help="the host's name in the org")
    forget = rs.add_parser("forget", help="forget this machine's host credential")
    forget.add_argument("--org", required=True)
    sup = rs.add_parser("supervise", help="run this host's reactors until stopped (a service or a terminal)")
    sup.add_argument("--org", required=True)
    sup.add_argument("--workdir", default=None, help="default: <home>/reactors/<org host>")
    sup.add_argument("--index", default="", help="the package index to install reactors from (default: uv's)")
    envs = sub.add_parser("envs", help="the environment store")
    es = envs.add_subparsers(dest="envs_command", required=True)
    es.add_parser("list", help="the environments, their size and use")
    gc = es.add_parser("gc", help="remove environments not used lately")
    gc.add_argument("--budget-gb", type=float, default=None, help="0 removes every unprotected environment")
    gc.add_argument("--dry-run", action="store_true", help="show what would be removed")
    for name in ("pin", "unpin"):
        es.add_parser(name, help=f"{'protect' if name == 'pin' else 'unprotect'} an environment from GC").add_argument(
            "hash", help="the environment's lock hash (see envs list)"
        )
    return p


def commands() -> list[tuple[str, str]]:
    """``(name, help)`` of each command, for the desktop's ``tgzr --help``."""
    for action in parser()._actions:  # noqa: SLF001 - argparse has no public accessor
        if isinstance(action, argparse._SubParsersAction):  # noqa: SLF001
            return [(a.dest, a.help or "") for a in action._choices_actions]  # noqa: SLF001
    return []


def _client(home: Path) -> AgentClient:
    from tgzr.libs.localserver import user_secret

    from .server import ensure_running

    inst = ensure_running(home, on_wait=lambda m: print(f"tgzr: {m}", file=sys.stderr, flush=True))
    return AgentClient(inst.url, user_secret() or "")


def _running_client(home: Path) -> AgentClient | None:
    """The home's agent when it runs: it must hear of a change of policy to try again what it
    refused. None: nothing runs, the files alone are written."""
    from tgzr.libs.localserver import user_secret

    from .server import running

    inst = running(home)
    return AgentClient(inst.url, user_secret() or "") if inst else None


def _size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024  # type: ignore[assignment]
    return str(n)


HOST_KEYRING = "tgzr.reactor-host"


def _host_credential(org: str) -> dict[str, str] | None:
    import keyring

    raw = keyring.get_password(HOST_KEYRING, org.rstrip("/"))
    return json.loads(raw) if raw else None


def _reactors(args: argparse.Namespace, home: Path) -> int:
    """``tgzr reactors enroll|forget|supervise`` (V3-D55)."""
    import keyring
    import keyring.errors

    org = args.org.rstrip("/")
    if args.reactors_command == "enroll":
        import httpx

        token = _client(home).token(org)
        r = httpx.post(f"{org}/hosts/enroll", json={"name": args.name}, headers={"Authorization": f"Bearer {token}"})
        if r.status_code != 200:
            print(f"tgzr: the org refused to enroll this host ({r.status_code}): {r.text[:300]}", file=sys.stderr)
            return 1
        cred = r.json()
        keyring.set_password(HOST_KEYRING, org, json.dumps(cred))
        print(f"this machine is enrolled as reactor host {args.name!r}; run 'tgzr reactors supervise --org {org}'")
        return 0
    if args.reactors_command == "forget":
        try:
            keyring.delete_password(HOST_KEYRING, org)
        except keyring.errors.PasswordDeleteError:
            pass
        print("host credential forgotten (an org admin removes the host in the org)")
        return 0
    cred = _host_credential(org)
    if cred is None:
        print(f"tgzr: this machine is not enrolled for {org}: run 'tgzr reactors enroll' first", file=sys.stderr)
        return 1
    import signal
    import threading
    import urllib.parse

    import httpx
    from tgzr.orgs.connect.supervisor import Supervised, Supervisor

    http = httpx.Client(timeout=60, auth=(cred["host_id"], cred["secret"]))

    def list_reactors() -> list[Supervised]:
        r = http.get(f"{org}/hosts/me/reactors")
        r.raise_for_status()
        return [Supervised(x["name"], x["package"], x["version"], x["script"]) for x in r.json()]

    def mint(name: str) -> tuple[str, float]:
        r = http.post(f"{org}/reactors/{urllib.parse.quote(name)}/token")
        r.raise_for_status()
        body = r.json()
        return body["access_token"], float(body["expires_in"])

    workdir = Path(args.workdir) if args.workdir else home / "reactors" / (urllib.parse.urlparse(org).netloc or "org")
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    print(f"supervising host {cred.get('name', '')!r}'s reactors for {org} (in {workdir}); Ctrl-C stops them")
    try:
        Supervisor(org, list_reactors, mint, workdir, index=args.index).run(stop)
    except KeyboardInterrupt:
        pass
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    home = home_dir_from(args.home_dir)
    if args.command == "reactors":
        return _reactors(args, home)
    if args.command == "approve":
        from .managed import ManagedPolicy, Managing

        agent_dir = home / "agent"
        client = _running_client(home)
        try:
            if client is not None:
                client.approve(args.url, args.name)
            else:
                ManagedPolicy(agent_dir, Managing(agent_dir, list), lambda _org: {}).approve(args.url, args.name)
        except AgentError as e:
            print(f"tgzr approve: {e}", file=sys.stderr)
            return 1
        print(f"approved publisher {args.name or args.url}")
        return 0
    if args.command == "managed-by":
        from tgzr.edge.home_manager import normalize_url

        from .managed import Managing

        managing = Managing(home / "agent", list)
        if args.org is not None:
            try:
                org = None if args.org.lower() == "none" else normalize_url(args.org)
                client = _running_client(home)
                if client is not None:
                    client.set_managed_by(org)
                else:
                    managing.set(org)
            except (ValueError, AgentError) as e:
                print(f"tgzr managed-by: {e}", file=sys.stderr)
                return 2
        current = managing.recorded()
        if not current[0]:
            print("not recorded: the first org added manages this home (a home with several orgs is unmanaged)")
        else:
            print(
                f"managed by {current[1]}" if current[1] else "unmanaged: you approve each publisher (tgzr approve URL)"
            )
        return 0
    if args.command == "agent":
        from .server import AlreadyRunning, serve

        try:
            return serve(home, port=args.port)
        except AlreadyRunning as e:
            print(f"tgzr agent: {e}", file=sys.stderr)
            return 3
    try:
        client = _client(home)
        if args.command == "signin":
            client.sign_in(args.org)
            print(f"signed in to {args.org}")
        elif args.command == "signout":
            client.sign_out(args.org)
            print(f"signed out of {args.org}")
        elif args.envs_command == "list":
            rows = client.environments()
            if not rows:
                print("no environments")
            for row in rows:
                flags = ",".join(f for f in ("pinned", "ui") if row.get(f)) or "-"
                print(
                    f"{row['hash'][:16]}  {row['status']:<6} {_size(int(row.get('size') or 0)):>9}  "
                    f"last used {row.get('last_used_at') or '?'}  {flags}"
                )
        elif args.envs_command == "gc":
            result = client.gc(args.budget_gb, args.dry_run)
            verb = "would remove" if args.dry_run else "removed"
            print(f"{verb} {len(result['removed'])} environment(s), {_size(int(result['freed']))}")
        elif args.envs_command in ("pin", "unpin"):
            client.pin(args.hash, args.envs_command == "pin")
            print(f"{args.envs_command}ned {args.hash}")
    except AgentError as e:
        print(f"tgzr: {e}", file=sys.stderr)
        return 1
    except TimeoutError as e:
        print(f"tgzr: {e}", file=sys.stderr)
        return 1
    return 0

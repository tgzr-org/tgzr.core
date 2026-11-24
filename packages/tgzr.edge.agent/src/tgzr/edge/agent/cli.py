"""The ``tgzr`` command (agent part).

``tgzr.edge.desktop`` owns the ``tgzr`` command and hands these
sub-commands to :func:`main`; this package keeps the ``tgzr-agent`` script.

::

    tgzr [--home-dir PATH] agent                         # run the agent (also: --headless later)
    tgzr signin --org URL | signout --org URL
    tgzr run --org URL --context ENTITY [--profile python] [--detach] -- ARGV...
    tgzr python --org URL --context ENTITY [--profile python] [ARGS...]
    tgzr envs list | gc [--budget-gb N] [--dry-run] | pin HASH | unpin HASH
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from tgzr.edge.home_manager import home_dir_from

from .client import AgentClient, AgentError

__all__ = ["main"]


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tgzr", description="TGZR: the local agent's commands")
    p.add_argument("--home-dir", help="the home dir (default: TGZR_HOME, else the user's default home)")
    sub = p.add_subparsers(dest="command", required=True)
    agent = sub.add_parser("agent", help="run the agent (one per user session)")
    agent.add_argument("--port", type=int, default=0)
    managed = sub.add_parser(
        "managed-by", help="the org whose publisher policy this home follows (V3-D26): show it, or set it"
    )
    managed.add_argument("org", nargs="?", help="the org's URL, or 'none' for an unmanaged home")
    approve = sub.add_parser("approve", help="accept a package publisher on this unmanaged home (once)")
    approve.add_argument("url", help="the publisher's index URL")
    approve.add_argument("--name", default="", help="the publisher's name")
    for name in ("signin", "signout"):
        sp = sub.add_parser(name, help=f"{name} an org (the agent keeps the tokens)")
        sp.add_argument("--org", required=True)
    for name in ("run", "python"):
        sp = sub.add_parser(name, help="run a command in an entity's context" if name == "run" else "run Python there")
        sp.add_argument("--org", required=True)
        sp.add_argument("--context", required=True, help="the entity id")
        sp.add_argument("--profile", default="python")
        sp.add_argument("--detach", action="store_true", help="let the agent start it and return at once")
        sp.add_argument("argv", nargs=argparse.REMAINDER)
    envs = sub.add_parser("envs", help="the environment store")
    es = envs.add_subparsers(dest="envs_command", required=True)
    es.add_parser("list")
    gc = es.add_parser("gc")
    gc.add_argument("--budget-gb", type=float, default=None, help="0 removes every unprotected environment")
    gc.add_argument("--dry-run", action="store_true")
    for name in ("pin", "unpin"):
        es.add_parser(name).add_argument("hash")
    return p


def _client(home: Path) -> AgentClient:
    from tgzr.libs.localserver import user_secret

    from .server import ensure_running

    inst = ensure_running(home)
    return AgentClient(inst.url, user_secret() or "")


def _size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024  # type: ignore[assignment]
    return str(n)


def _run(client: AgentClient, args: argparse.Namespace) -> int:
    argv = list(args.argv)
    if argv and argv[0] == "--":
        argv = argv[1:]
    if args.command == "python":
        argv = ["python", *argv]
    is_dcc = str(args.profile).startswith("dcc:")  # argv are the files to open (dcc.md)
    if not argv and not is_dcc:
        print("tgzr run: nothing to run (give the command after --)", file=sys.stderr)
        return 2
    body = {"org": args.org, "entity_id": args.context, "profile": args.profile, "argv": argv, "cwd": str(Path.cwd())}

    def progress(msg: str) -> None:
        print(f"tgzr: {msg}", file=sys.stderr)

    # Build first with progress on the terminal; /run then finds it ready. A DCC's
    # environment depends on the install the agent picks: /run probes and builds it.
    if not is_dcc:
        ensured = client.ensure(
            {"org": args.org, "context": {"entity_id": args.context, "profile": args.profile}}, progress
        )
        if ensured.get("note"):
            progress(str(ensured["note"]))
    else:
        body["dcc"] = str(args.profile)[4:]
    if args.detach:
        record = client.run({**body, "detach": True})
        print(json.dumps(record))
        return 0
    plan = client.run({**body, "detach": False})
    proc = subprocess.Popen(plan["argv"], env=plan["env"], cwd=plan.get("cwd"))
    client.attach(plan["id"], proc.pid)
    try:
        return proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
        return proc.wait()


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    home = home_dir_from(args.home_dir)
    if args.command == "approve":
        from .managed import ManagedPolicy, Managing

        agent_dir = home / "agent"
        ManagedPolicy(agent_dir, Managing(agent_dir, list), lambda _org: {}).approve(args.url, args.name)
        print(f"approved publisher {args.name or args.url}")
        return 0
    if args.command == "managed-by":
        from tgzr.edge.home_manager import normalize_url

        from .managed import Managing

        managing = Managing(home / "agent", list)
        if args.org is not None:
            try:
                managing.set(None if args.org.lower() == "none" else normalize_url(args.org))
            except ValueError as e:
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
        elif args.command in ("run", "python"):
            return _run(client, args)
        elif args.envs_command == "list":
            rows = client.environments()
            if not rows:
                print("no environments")
            for row in rows:
                flags = ",".join(f for f in ("pinned", "in_use", "ui") if row.get(f)) or "-"
                print(
                    f"{row['hash'][:16]}  {row['kind']:<6} {row['status']:<6} {_size(int(row.get('size') or 0)):>9}  "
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

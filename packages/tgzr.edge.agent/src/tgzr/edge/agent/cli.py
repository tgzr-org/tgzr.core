"""The ``tgzr`` command (agent part).

``tgzr.edge.desktop`` owns the ``tgzr`` command and hands these
sub-commands to :func:`main`; this package keeps the ``tgzr-agent`` script.

::

    tgzr [--home-dir PATH] agent                         # run the agent (also: --headless later)
    tgzr signin --org URL | signout --org URL
    tgzr run --org URL --context ENTITY [--profile python] [--detach] [--with-services]
             [--background] [--entry package.module:function] [--lock HASH] -- ARGV...
    tgzr python --org URL --context ENTITY [--profile python] [--with-services] [ARGS...]
    tgzr envs list | gc [--budget-gb N] [--dry-run] | pin HASH | unpin HASH
    tgzr envs ensure --org URL --lock HASH [--kind venv|target] [--interpreter X]
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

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
    for name in ("run", "python"):
        sp = sub.add_parser(name, help=f"run {'a command' if name == 'run' else 'Python'} in an entity's context")
        sp.add_argument("--org", required=True, help="the org's URL")
        sp.add_argument("--context", required=True, help="the entity id")
        sp.add_argument("--profile", default="python", help="the environment profile (default: python)")
        sp.add_argument("--detach", action="store_true", help="let the agent start it and return at once")
        sp.add_argument("--background", action="store_true", help="a DCC without its window (blender -b; V3-D52)")
        sp.add_argument(
            "--entry",
            default=None,
            help="package.module:function to call: inside the DCC after its plugins load, or instead of a"
            " command for the python profile (its arguments after --)",
        )
        sp.add_argument(
            "--env",
            action="append",
            metavar="KEY=VALUE",
            help="an environment variable for the process (repeatable): frames of a farm task...",
        )
        sp.add_argument(
            "--lock",
            default=None,
            help="run in this lock hash's environment instead of the context's current one (a farm job's)",
        )
        sp.add_argument(
            "--with-services",
            action="store_true",
            help="bind the tgzr.edge.services packages for tgzr.orgs.connect.script.current.service() (V3-D48)",
        )
        sp.add_argument(
            "argv",
            nargs=argparse.REMAINDER,
            help="after --: the command to run" if name == "run" else "arguments for Python",
        )
    rx = sub.add_parser("reactors", help="run the org's reactors declared placement: lan on this machine (V3-D55)")
    rs = rx.add_subparsers(dest="reactors_command", required=True)
    enroll = rs.add_parser("enroll", help="enroll this machine as a reactor host (needs org:self#reactor_host)")
    enroll.add_argument("--org", required=True, help="the org's URL (you must be signed in: tgzr signin)")
    enroll.add_argument("--name", required=True, help="the host's name in the org")
    report = rs.add_parser(
        "report-dccs", help="send this host's DCC installs to the org (V3-D57: it resolves farm DCC environments)"
    )
    report.add_argument("--org", required=True)
    forget = rs.add_parser("forget", help="forget this machine's host credential")
    forget.add_argument("--org", required=True)
    sup = rs.add_parser("supervise", help="run this host's reactors until stopped (a service or a terminal)")
    sup.add_argument("--org", required=True)
    sup.add_argument("--workdir", default=None, help="default: <home>/reactors/<org host>")
    sup.add_argument("--index", default="", help="the package index to install reactors from (default: uv's)")
    lc = sub.add_parser("launchers", help="what the launchers of a context find on this computer (V3-D60)")
    lc.add_argument("--org", required=True, help="the org's URL")
    lc.add_argument("--context", required=True, help="the entity id (its `launchers` environment profile)")
    lc.add_argument("--refresh", action="store_true", help="probe again (a DCC installed or removed since)")
    lc.add_argument("--json", action="store_true", help="the catalog as JSON")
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
    ensure = es.add_parser("ensure", help="build a lock hash's environment if missing (a farm job's pre-task step)")
    ensure.add_argument("--org", required=True, help="the org's URL (where the lock is fetched)")
    ensure.add_argument("--lock", required=True, help="the lock hash")
    ensure.add_argument("--kind", choices=["venv", "target"], default="venv", help="venv (default) or a DCC's folder")
    ensure.add_argument("--interpreter", default="", help="venv: a Python version (default: the lock's)")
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
    if args.command == "python" and not args.entry:
        argv = ["python", *argv]
    is_dcc = str(args.profile).startswith("dcc:")  # argv are the files to open (dcc.md)
    if not argv and not is_dcc and not args.entry:
        print("tgzr run: nothing to run (give the command after --)", file=sys.stderr)
        return 2
    body: dict[str, Any] = {
        "org": args.org,
        "entity_id": args.context,
        "profile": args.profile,
        "argv": argv,
        "cwd": str(Path.cwd()),
    }
    if args.with_services:
        body["env"] = {"TGZR_SERVICES": "1"}
    if args.background:
        body["background"] = True
    if args.entry:
        body["entry"] = args.entry
    if args.lock:
        body["lock_hash"] = args.lock
        if os.environ.get("TGZR_JOB_TOKEN"):  # a farm node: the job's token, not a member's sign-in (V3-D33)
            body["job_token"] = os.environ["TGZR_JOB_TOKEN"]
    for item in args.env or ():
        key, sep, value = item.partition("=")
        if not sep or not key:
            print(f"tgzr run: --env takes KEY=VALUE, got {item!r}", file=sys.stderr)
            return 2
        body.setdefault("env", {})[key] = value

    def progress(msg: str) -> None:
        print(f"tgzr: {msg}", file=sys.stderr)

    # Build first with progress on the terminal; /run then finds it ready. A DCC's
    # environment depends on the install the agent picks: /run probes and builds it.
    if not is_dcc:
        what: dict[str, Any] = (
            {"lock_hash": args.lock, "job_token": body.get("job_token")}
            if args.lock
            else {"context": {"entity_id": args.context, "profile": args.profile}}
        )
        ensured = client.ensure({"org": args.org, **what}, progress)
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
        code = proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
        code = proc.wait()
    try:
        client.ended(plan["id"], code)
    except AgentError:
        pass  # the agent restarted meanwhile: the exit code is ours to return anyway
    return code


HOST_KEYRING = "tgzr.reactor-host"


def _host_credential(org: str) -> dict[str, str] | None:
    import keyring

    raw = keyring.get_password(HOST_KEYRING, org.rstrip("/"))
    return json.loads(raw) if raw else None


def _launchers(client: AgentClient, args: argparse.Namespace) -> int:
    body = {"org": args.org, "entity_id": args.context, "refresh": bool(args.refresh)}
    catalog = client.launchers(body)
    if args.json:
        print(json.dumps(catalog, indent=1))
        return 0
    for error in catalog.get("errors") or []:
        print(f"! {error}")
    launchers = catalog.get("launchers") or {}
    if not launchers:
        print("no launcher in this context's `launchers` environment (add e.g. tgzr.dcc.blender to it)")
    for name, entry in sorted(launchers.items()):
        print(f"{entry.get('title') or name} ({name}, {entry.get('kind')})")
        for i in entry.get("installs") or []:
            probe = i.get("probe") or {}
            what = f"{probe.get('dcc_version')}, Python {probe.get('python_version')}" if probe else ""
            print(f"  {i['executable']}" + (f"  [{what}]" if what else ""))
        if not entry.get("installs"):
            print(f"  not found (install it, or list its executable in {entry.get('paths_env_var')})")
        for error in entry.get("errors") or []:
            print(f"  ! {error}")
    return 0


def _report_dccs(http: Any, org: str, home: Path) -> str:
    """Probe this machine's DCCs with the org's `launchers` environment and send them
    (``POST /hosts/me/dccs``); a sentence."""
    from tgzr.dcc.core.catalog import LauncherCatalog

    from .agent import host_target
    from .dcc import farm_dccs

    r = http.post(f"{org}/hosts/me/launchers", json=host_target())
    r.raise_for_status()
    lock = r.json()
    if not lock.get("lock_hash"):
        raise RuntimeError(f"the org could not resolve its `launchers` environment: {lock.get('error')}")
    catalog = LauncherCatalog.model_validate(
        _client(home).launchers({"org": org, "lock_hash": lock["lock_hash"], "lock_text": lock.get("lock_text")})
    )
    dccs = farm_dccs(catalog)
    r = http.post(f"{org}/hosts/me/dccs", json={"dccs": dccs})
    r.raise_for_status()
    names = ", ".join(f"{d['name']} {d['version']}" for d in dccs) or "none"
    return f"DCC installs reported to {org}: {names}" + ("" if r.json().get("changed") else " (unchanged)")


def _reactors(args: argparse.Namespace, home: Path) -> int:
    """``tgzr reactors enroll|report-dccs|forget|supervise`` (V3-D55, V3-D57)."""
    import keyring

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
        try:  # the farm's DCC catalog (V3-D57); not fatal: 'tgzr reactors report-dccs' again later
            with httpx.Client(timeout=60, auth=(cred["host_id"], cred["secret"])) as http:
                print(_report_dccs(http, org, home))
        except Exception as e:  # noqa: BLE001
            print(f"tgzr: the DCC installs were not reported ({e}): run 'tgzr reactors report-dccs'", file=sys.stderr)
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
    if args.reactors_command == "report-dccs":
        try:
            print(_report_dccs(http, org, home))
        except httpx.HTTPError as e:
            print(f"tgzr: the org refused the report: {e}", file=sys.stderr)
            return 1
        return 0
    try:  # a host's DCCs may have changed since it last ran (V3-D57)
        print(_report_dccs(http, org, home))
    except Exception as e:  # noqa: BLE001 - the reactors still run
        print(f"tgzr: the DCC installs were not reported ({e})", file=sys.stderr)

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
        elif args.command == "launchers":
            return _launchers(client, args)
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
        elif args.envs_command == "ensure":
            body = {"org": args.org, "lock_hash": args.lock, "kind": args.kind, "interpreter": args.interpreter}
            if os.environ.get("TGZR_JOB_TOKEN"):
                body["job_token"] = os.environ["TGZR_JOB_TOKEN"]
            env = client.ensure(body, lambda m: print(f"tgzr: {m}", file=sys.stderr))
            print(json.dumps(env))
    except AgentError as e:
        print(f"tgzr: {e}", file=sys.stderr)
        return 1
    except TimeoutError as e:
        print(f"tgzr: {e}", file=sys.stderr)
        return 1
    return 0

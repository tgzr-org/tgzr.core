"""The ``tgzr`` command (desktop.md "Command line"), the same for every desktop window.

::

    tgzr [--home-dir PATH] [--org URL|NAME] [--single] [--reload] [--dev-repo PATH] [tgzr://link]   # the desktop
    tgzr --headless                         # the agent only, no window
    tgzr --web [--reload] [--org URL|NAME]  # development: org clients in browser tabs
    tgzr agent|signin|signout|run|python|envs|approve|managed-by ...   # handed to tgzr.edge.agent.cli
    tgzr self update                        # the executable: the newest version (tgzr.edge.bootstrap)

Logic only: each window package (``tgzr.edge.desktop_qt``, ``tgzr.edge.desktop_rust``) calls
:func:`main` with its own :class:`DesktopWindow`, whose ``run`` imports the window when needed.
"""

from __future__ import annotations

import argparse
import sys
import urllib.parse
import webbrowser
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tgzr.edge.home_manager import AmbiguousOrg, Home, NotAHome, UnknownOrg, home_dir_from, normalize_url
from tgzr.edge.home_manager.home import read_json, write_json

from .deeplink import DeepLink, DeepLinkError, parse_link

__all__ = [
    "AGENT_COMMANDS",
    "DesktopOptions",
    "DesktopWindow",
    "UsageError",
    "main",
    "parse_options",
    "split_home",
    "with_path",
]

AGENT_COMMANDS = frozenset({"agent", "signin", "signout", "envs", "approve", "managed-by", "reactors"})


class UsageError(Exception):
    pass


@dataclass(frozen=True)
class DesktopWindow:
    """One of the desktop windows, given to :func:`main` by its package."""

    package: str  # what ``python -m`` starts: "tgzr.edge.desktop_qt"
    run: Callable[..., int]  # run(opts, client, directory_error="") -> exit code


@dataclass
class DesktopOptions:
    home: Path
    org: str | None = None
    single: bool = False
    headless: bool = False
    web: bool = False
    reload: bool = False
    dev_repo: str | None = None
    link: DeepLink | None = None
    raw_link: str = ""

    def start_options(self) -> dict[str, Any]:
        """The body of ``POST /clients/{org}/start``."""
        opts: dict[str, Any] = {"window": "browser" if self.web else "none", "desktop": not self.web}
        if self.reload:
            opts["reload"] = True
        if self.dev_repo:
            opts["dev_repo"] = self.dev_repo
        return opts


def split_home(argv: Sequence[str]) -> tuple[str | None, list[str]]:
    """``--home-dir`` may come first, before an agent sub-command."""
    home: str | None = None
    rest: list[str] = []
    it = iter(argv)
    for arg in it:
        if arg == "--home-dir":
            home = next(it, None)
            if home is None:
                raise UsageError("--home-dir needs a path")
        elif arg.startswith("--home-dir="):
            home = arg.split("=", 1)[1]
        else:
            rest.append(arg)
            if len(rest) == 1 and arg in AGENT_COMMANDS | {"self"}:
                rest.extend(it)  # the sub-command's own arguments are left alone
    return home, rest


def _parser() -> argparse.ArgumentParser:
    from tgzr.edge.agent.cli import commands

    rows = [*commands(), ("self update", "install the newest TGZR (the tgzr executable only)")]
    width = max(len(name) for name, _ in rows)
    listed = "\n".join(f"  {name:<{width}}  {help}" for name, help in rows)
    p = argparse.ArgumentParser(
        prog="tgzr",
        usage="tgzr [--home-dir PATH] [options] [tgzr://link]\n       tgzr [--home-dir PATH] <command> ...",
        description="TGZR: one window for all your orgs",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=f"commands:\n{listed}\n\n'tgzr <command> --help' shows a command's options.",
    )
    p.add_argument(
        "--home-dir",
        metavar="PATH",
        help="the home dir (default: TGZR_HOME, else the user's default home); also before a command",
    )
    p.add_argument(
        "--org",
        metavar="URL|NAME",
        help="open this org: a URL (added to the home if new) or the name of one of its orgs; "
        "a new home without one gets the TGZR org directory's default org",
    )
    p.add_argument("--single", action="store_true", help="one org, no rail")
    p.add_argument("--headless", action="store_true", help="the agent only, no window (servers)")
    p.add_argument("--web", action="store_true", help="development: org clients in browser tabs")
    p.add_argument(
        "--reload",
        action="store_true",
        help="development: org clients restart when their code changes (window or --web)",
    )
    p.add_argument(
        "--dev-repo", metavar="PATH", help="development: UI environments use this tgzr.core repository, editable"
    )
    p.add_argument("link", nargs="?", help="a tgzr:// link")
    return p


def parse_options(argv: Sequence[str], home: str | None = None) -> DesktopOptions:
    try:
        args = _parser().parse_args(list(argv))
    except SystemExit as e:
        if e.code:
            raise UsageError("bad arguments (tgzr --help)") from None
        raise
    opts = DesktopOptions(
        home=home_dir_from(home),
        single=args.single,
        headless=args.headless,
        web=args.web,
        reload=args.reload,
        dev_repo=str(Path(args.dev_repo).expanduser().resolve()) if args.dev_repo else None,
    )
    if args.org:
        opts.org = org_url_from(args.org, opts.home)
    if args.link:
        try:
            opts.link = parse_link(args.link)
        except DeepLinkError as e:
            raise UsageError(str(e)) from None
        opts.raw_link = args.link
    if opts.headless and (opts.single or opts.web or opts.reload or opts.link or opts.dev_repo):
        raise UsageError(
            "--headless runs the agent only: it does not go with --single, --web, --reload, --dev-repo or a link"
        )
    if opts.single and opts.web:
        raise UsageError("--single is for the window; --web opens browser tabs")
    return opts


def org_url_from(value: str, home: Path) -> str:
    """``--org``: a URL, or the name of an org of the home (case and surrounding spaces ignored)."""
    try:
        if "://" in value:
            return normalize_url(value)
        return Home.open(home).org_named(value).url
    except NotAHome:
        raise UsageError(
            f"no org named {value.strip()!r}: {home} is not a tgzr home yet (give the org's URL)"
        ) from None
    except (ValueError, UnknownOrg, AmbiguousOrg) as e:
        raise UsageError(str(e)) from None


def with_path(launch_url: str, path: str) -> str:
    """A launch link that lands on ``path`` (the guard keeps the path after the swap)."""
    parts = urllib.parse.urlsplit(launch_url)
    launch = urllib.parse.parse_qs(parts.query).get("launch", [""])[0]
    target = urllib.parse.urlsplit(path or "/")
    query = urllib.parse.parse_qsl(target.query)
    if launch:
        query.append(("launch", launch))
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, target.path or "/", urllib.parse.urlencode(query), ""))


# -- desktop state ----------------------------------------------------------------


def state_file(home: Path) -> Path:
    return home / "desktop" / "state.json"


def _state(home: Path) -> dict[str, Any]:
    try:
        data: Any = read_json(state_file(home))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _remember(home: Path, **values: Any) -> None:
    state_file(home).parent.mkdir(parents=True, exist_ok=True)
    write_json(state_file(home), {**_state(home), **values})


def last_org(home: Path) -> str | None:
    org = _state(home).get("last_org")
    return str(org) if org else None


def remember_org(home: Path, org: str) -> None:
    _remember(home, last_org=org)


def rail_hidden(home: Path) -> bool:
    """The org rail is hidden unless shown from the tray menu (kept across restarts)."""
    return bool(_state(home).get("rail_hidden", True))


def remember_rail_hidden(home: Path, hidden: bool) -> None:
    _remember(home, rail_hidden=hidden)


def orgs_to_open(opts: DesktopOptions, known: Sequence[str]) -> tuple[list[str], str | None]:
    """The orgs of the rail and the one shown first."""
    first = opts.link.org_url(known) if opts.link else opts.org
    first = first or last_org(opts.home) or (known[0] if known else None)
    if opts.single:
        return ([first] if first else []), first
    rail = list(known)
    if first and first not in rail:
        rail.append(first)
    return rail, first


# -- running ----------------------------------------------------------------------


def _agent_client(home: Path) -> Any:
    from tgzr.edge.agent import AgentClient
    from tgzr.edge.agent.server import ensure_running
    from tgzr.libs.localserver import user_secret

    inst = ensure_running(home, on_wait=lambda m: print(f"tgzr: {m}", file=sys.stderr, flush=True))
    return AgentClient(inst.url, user_secret() or "")


def allow_foreground() -> None:
    """Let the running desktop come to the front: Windows refuses that to a background
    process unless the process the user just started passes its right on (ASFW_ANY)."""
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.AllowSetForegroundWindow(-1)  # type: ignore[attr-defined]


def self_update() -> int:
    """The executable's launcher answers ``tgzr self update`` before the desktop is loaded
    (tgzr.edge.bootstrap.update): here, this ``tgzr`` is not the executable."""
    print("tgzr self update: this tgzr is not the tgzr executable (update it with uv instead)", file=sys.stderr)
    return 2


def not_reloading(opts: DesktopOptions, org: str, row: dict[str, Any]) -> str:
    """With ``--reload``: a warning when the org's client was already running without it
    (one client per org: the agent answers the running one)."""
    if not opts.reload or row.get("reload", True):
        return ""
    return f"{org}: its client was already running without --reload; stop it (Manage, or tgzr agent) to reload"


def invitation_needed(name: str, error: Any) -> str:
    """What to tell a signed-in user the org does not know (``error``: an ``AgentError``)."""
    return (
        f"You need an invitation to open {name}.\n{error.detail}\n"
        "To use another account, sign out of the org (Manage, Connections; or tgzr signout --org URL) "
        "and sign in again."
    )


def start_signed_in(client: Any, org: str, options: dict[str, Any]) -> dict[str, Any]:
    """Start ``org``'s client. An org never opened on this computer needs a sign-in first:
    the browser opens, then the start goes on."""
    from tgzr.edge.agent import AgentError

    try:
        return client.start_client(org, **options)
    except AgentError as e:
        if e.code != "not_signed_in":
            raise
    print(f"tgzr: sign in to {org} in your browser", file=sys.stderr, flush=True)
    client.sign_in(org)
    return client.start_client(org, **options)


def run_web(opts: DesktopOptions, client: Any, open_url: Callable[[str], Any] = webbrowser.open) -> int:
    from tgzr.edge.home_manager import Home

    known = [o.url for o in Home.create(opts.home).orgs()]
    rail, first = orgs_to_open(opts, known)
    targets = [first] if (opts.org or opts.link) and first else rail
    if not targets:
        print("tgzr --web: no org yet (give --org URL)", file=sys.stderr)
        return 2
    for org in targets:
        row = start_signed_in(client, org, opts.start_options())
        path = opts.link.client_path() if opts.link and org == first else "/"
        open_url(with_path(row["launch_url"], path))
        # A browser tab cannot tell the agent it is shown: mark it, or the agent stops the
        # client as a hidden warm one after its idle minutes while the tab is in use.
        client.client_shown(org, True)
        print(f"{org}: {row['origin']}" + (f" ({row['message']})" if row.get("message") else ""))
        if warning := not_reloading(opts, org, row):
            print(f"tgzr: {warning}", file=sys.stderr)
    return 0


def run(opts: DesktopOptions, window: DesktopWindow) -> int:
    from tgzr.edge.agent import AgentError
    from tgzr.edge.agent import cli as agent_cli
    from tgzr.edge.home_manager import Home
    from tgzr.edge.home_manager.paths import HOME_FILE

    from .directory import DirectoryError, resolve_default_org

    fresh = not (opts.home / HOME_FILE).is_file()
    home = Home.create(opts.home)
    if fresh and not opts.org and not opts.link:
        home.default_org_pending = True
    if opts.org:
        home.add_org(opts.org)
    directory_error = ""
    try:
        resolve_default_org(home)
    except DirectoryError as e:
        if opts.headless or opts.web:
            print(f"tgzr: {e} (the next start tries again; or give --org URL)", file=sys.stderr)
            return 1
        directory_error = str(e)  # the window shows it in a dialog
    if opts.headless:
        return agent_cli.main(["--home-dir", str(opts.home), "agent"])
    try:
        client = _agent_client(opts.home)
        if opts.raw_link:
            allow_foreground()
            if client.desktop_open(opts.raw_link):
                return 0  # handed to the running desktop
        if opts.web:
            return run_web(opts, client)
    except (AgentError, TimeoutError) as e:
        needed = isinstance(e, AgentError) and e.code == "membership_required"
        print(f"tgzr: {invitation_needed('this org', e) if needed else e}", file=sys.stderr)
        return 1
    return window.run(opts, client, directory_error=directory_error)


def main(argv: Sequence[str] | None = None, *, window: DesktopWindow) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        home, rest = split_home(argv)
        first = rest[0] if rest else ""
        if first in AGENT_COMMANDS:
            from tgzr.edge.agent import cli as agent_cli

            return agent_cli.main([*(["--home-dir", home] if home else []), *rest])
        if first == "self":
            if rest[1:] != ["update"]:
                raise UsageError("tgzr self update")
            return self_update()
        opts = parse_options(rest, home)
    except UsageError as e:
        print(f"tgzr: {e}", file=sys.stderr)
        return 2
    return run(opts, window)

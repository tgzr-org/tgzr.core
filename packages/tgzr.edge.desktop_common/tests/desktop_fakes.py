"""A fake agent and a fake window for the desktop's logic: work runs at once, or when told."""

from __future__ import annotations

from typing import Any

from tgzr.edge.agent import AgentError
from tgzr.edge.desktop_common.cli import DesktopOptions
from tgzr.edge.desktop_common.desktop import Desktop
from tgzr.edge.home_manager import Home, OrgUnreachable

A, B = "https://a.example", "https://b.example"


class FakeAgent:
    url = "http://127.0.0.1:1"

    def __init__(self):
        self.started, self.shown, self.replies, self.forced, self.signed_in = [], [], [], [], []
        self.pinned, self.stopped = [], []
        self.refuse: dict[str, AgentError] = {}
        self.answer = {}  # more of start_client's answer
        self.approvals, self.managed_by, self.recorded = {}, None, False
        self.settings = {"warm_clients": 3, "idle_minutes": 20, "warm_memory_mb": 1024}

    def start_client(self, org, **opts):
        self.started.append(org)
        if org in self.refuse:
            raise self.refuse[org]
        return {
            "launch_url": "http://127.0.0.1:9/?launch=L",
            "message": "",
            "origin": "http://127.0.0.1:9",
            **self.answer,
        }

    def stop_client(self, org):
        self.stopped.append(org)

    def client_link(self, org):
        return "http://127.0.0.1:10/?launch=M"

    def client_shown(self, org, shown):
        self.shown.append((org, shown))

    def sign_in(self, org):
        self.signed_in.append(org)
        self.refuse.pop(org, None)

    def sign_out(self, org):
        self.signed_in.append(f"-{org}")

    def shutdown(self, force=False):
        self.forced.append(force)

    def host_reply(self, rid, result=None, error=None):
        self.replies.append((rid, result))

    def environments(self):
        return [
            {"hash": "h" * 40, "status": "ready", "size": 2048, "last_used_at": "today", "pinned": True, "ui": True}
        ]

    def pin(self, lock_hash, pinned=True):
        self.pinned.append((lock_hash, pinned))

    def gc(self):
        return {"removed": ["x", "y"], "freed": 3 * 1024 * 1024}

    def health(self):
        return {"ok": True, "version": "0.306"}

    def clients(self):
        return []

    def client_settings(self):
        return dict(self.settings)

    def set_client_settings(self, **values):
        self.settings = values

    def policy(self):
        accepted = {"platform": "https://pkgs.example/simple"} if self.managed_by else None
        return {
            "managed_by": self.managed_by,
            "recorded": self.recorded,
            "approvals": dict(self.approvals),
            "accepted": accepted,
        }

    def set_managed_by(self, org):
        self.managed_by, self.recorded = org, True

    def approve(self, url, name=""):
        self.approvals[url] = name or url

    def revoke_approval(self, url):
        self.approvals.pop(url, None)


class FakeDisplay:
    """Records what the desktop asks of its window; answers questions with ``yes`` and ``paths``."""

    def __init__(self):
        self.done = []
        self.asked, self.told, self.picks, self.messages = [], [], [], []
        self.yes, self.paths, self.tray = True, [], True

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *args: self.done.append((name, *args))

    def changed(self):
        pass

    def has_tray(self):
        return self.tray

    def load(self, view, url):
        self.done.append(("load", view.window, view.org, url))

    def forget(self, view):
        self.done.append(("forget", view.window, view.org))

    def message(self, text, seconds):
        self.messages.append(text)

    def tell(self, text):
        self.told.append(text)

    def ask(self, title, text, detail, yes, answered):
        self.asked.append((title, text, detail, yes))
        answered(self.yes)

    def pick(self, kind, title, filters, picked):
        self.picks.append((kind, title, list(filters)))
        picked(self.paths)

    def did(self, name):
        return [d for d in self.done if d[0] == name]


class Background:
    """Runs the work at once; with ``held``, keeps it until :meth:`go`."""

    def __init__(self):
        self.held = False
        self.waiting = []

    def __call__(self, fn, callback):
        if self.held:
            self.waiting.append((fn, callback))
            return
        try:
            result, error = fn(), None
        except Exception as e:  # noqa: BLE001
            result, error = None, e
        callback(result, error)

    def go(self):
        self.held, waiting, self.waiting = False, self.waiting, []
        for fn, callback in waiting:
            self(fn, callback)


def unreachable(url, timeout=5.0):
    raise OrgUnreachable(f"{url}: no network in the tests")


def make_desktop(
    home_path, agent=None, *, orgs=((A, "Alpha"), (B, "Beta")), fetch_info=unreachable, pid=None, **opts
) -> Any:
    home = Home.create(home_path)
    for url, name in orgs:
        home.add_org(url, name)
    display, background = FakeDisplay(), Background()
    options = DesktopOptions(home=home_path, **opts)
    desktop = Desktop(
        options, agent or FakeAgent(), display, background, fetch_info=fetch_info, find_agent=lambda _home: pid
    )
    return desktop

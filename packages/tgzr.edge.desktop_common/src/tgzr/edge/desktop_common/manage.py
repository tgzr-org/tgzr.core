"""The Manage view's content (desktop.md: connections, environments, publishers, agent,
settings), without a user interface: :class:`Manage` reads the agent and the home, and does
what the window asks (:meth:`Manage.do`). The window only draws :attr:`Manage.content`."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from tgzr.edge.home_manager import normalize_url

if TYPE_CHECKING:
    from .desktop import Desktop

__all__ = [
    "RELOAD_NOTE",
    "TABS",
    "Manage",
    "agent_title",
    "client_cells",
    "environment_cells",
    "policy_note",
    "size_text",
]

TABS = ("connections", "environments", "publishers", "agent", "settings")
RELOAD_NOTE = "reload mode: org clients restart when their code changes"
PUBLISHERS_NOTE = (
    "This computer builds environments only from package indexes its managing org accepts (its publisher "
    "policy). Without a managing org, you approve each index yourself."
)


def size_text(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)


def agent_title(agent_version: str | None) -> str:
    """The version of the agent the desktop talks to: it can attach to an agent another TGZR
    (or a checkout) started."""
    return f"agent {agent_version}" if agent_version else "agent version unknown"


def environment_cells(row: dict[str, Any]) -> list[str]:
    """Hash, status, size, last used, flags."""
    flags = ", ".join(f for f in ("pinned", "ui") if row.get(f))
    values = [row["hash"][:16], row.get("status"), size_text(int(row.get("size") or 0)), row.get("last_used_at"), flags]
    return [str(v or "") for v in values]


def client_cells(row: dict[str, Any]) -> list[str]:
    """Org, state, memory, badge, UI environment, message."""
    memory = f"{row['memory_mb']:.0f} MB" if row.get("memory_mb") else ""
    values = [
        row.get("name"),
        row.get("state"),
        memory,
        row.get("badge"),
        (row.get("lock_hash") or "")[:12],
        row.get("message"),
    ]
    return ["" if v is None else str(v) for v in values]


def policy_note(policy: dict[str, Any]) -> str:
    """Who decides which package indexes this computer accepts."""
    managed_by = policy.get("managed_by")
    if managed_by:
        note = f"Managed by {policy.get('org_name') or managed_by}."
        if not policy.get("recorded"):
            note += " (the only org on this computer)"
        if policy.get("error"):
            note += f" Its policy cannot be read: {policy['error']}"
        return note
    if policy.get("recorded"):
        return "Unmanaged: you approve each index yourself."
    return "Unmanaged: this computer has several orgs and none was chosen. Choose one, or approve indexes."


class Manage:
    def __init__(self, desktop: Desktop) -> None:
        self.desktop = desktop
        self.client = desktop.client
        self.tab = TABS[0]
        self.content: dict[str, Any] = {
            "agent": agent_title(None),
            "agent_url": self.client.url,
            "reload_note": RELOAD_NOTE if desktop.opts.reload else "",
            "publishers_note": PUBLISHERS_NOTE,
            "orgs": [],
            "environments": [],
            "policy": {},
            "clients": [],
            "settings": {},
        }

    def view(self) -> dict[str, Any]:
        return {**self.content, "tab": self.tab, "tabs": list(TABS)}

    def _set(self, **values: Any) -> None:
        self.content.update(values)
        self.desktop.changed()

    def _run(self, fn: Callable[[], Any], done: Callable[[Any], None] | None = None) -> None:
        """``fn`` in the background; its error is told to the user."""

        def callback(result: Any, error: Exception | None) -> None:
            if error is not None:
                self.desktop.display.tell(str(error))
            elif done is not None:
                done(result)

        self.desktop.background(fn, callback)

    def refresh(self) -> None:
        self._set(orgs=[{"org": o.url, "text": f"{o.name}  —  {o.url}"} for o in self.desktop.home.orgs()])
        self._run(self.client.health, lambda h: self._set(agent=agent_title(h.get("version"))))
        self._run(self.client.environments, self._environments)
        self._read_policy()
        self._run(self.client.client_settings, lambda s: self._set(settings=s))
        self._run(self.client.clients, self.on_clients)

    def on_clients(self, rows: list[dict[str, Any]]) -> None:
        self._set(clients=[client_cells(r) for r in rows])

    def _environments(self, rows: list[dict[str, Any]]) -> None:
        self._set(environments=[{"hash": r["hash"], "cells": environment_cells(r)} for r in rows])

    def _read_policy(self) -> None:
        self._run(self.client.policy, self._policy)

    def _policy(self, p: dict[str, Any]) -> None:
        approvals = sorted((p.get("approvals") or {}).items())
        self._set(
            policy={
                "managed_by": p.get("managed_by") or "",
                "choices": [
                    {"org": "", "text": "None: I approve each index myself"},
                    *({"org": o.url, "text": f"{o.name}  —  {o.url}"} for o in self.desktop.home.orgs()),
                ],
                "note": policy_note(p),
                "accepted": [[name, url] for name, url in sorted((p.get("accepted") or {}).items())],
                "approvals": [
                    {"url": url, "text": url if name in ("", url) else f"{name}  —  {url}"} for url, name in approvals
                ],
            }
        )

    # -- what the window asks --------------------------------------------------------

    ACTIONS = frozenset(
        {
            "tab",
            "refresh",
            "add_org",
            "remove_org",
            "sign_in",
            "sign_out",
            "pin",
            "unpin",
            "clean_up",
            "set_managed_by",
            "approve_index",
            "revoke_index",
            "save_settings",
        }
    )

    def do(self, action: str, args: dict[str, Any]) -> None:
        """One of :attr:`ACTIONS`, with the arguments its method takes."""
        if action not in self.ACTIONS:
            raise ValueError(f"Manage has no action {action!r}")
        getattr(self, f"do_{action}")(**args)

    def do_tab(self, tab: str) -> None:
        if tab in TABS:
            self.tab = tab
            self.desktop.changed()

    def do_refresh(self) -> None:
        self.refresh()

    def do_add_org(self, url: str) -> None:
        if not url.strip():
            return
        try:
            org = normalize_url(url)
        except ValueError as e:
            self.desktop.display.tell(str(e))
            return
        self.desktop.add_rail(org)
        self.refresh()
        self._run(lambda: self.client.sign_in(org), lambda _r: self.desktop.select(org))

    def do_remove_org(self, org: str) -> None:
        def work() -> None:
            self.client.stop_client(org)
            self.desktop.home.remove_org(org)

        def answered(yes: bool) -> None:
            if yes:
                self._run(work, lambda _r: (self.desktop.remove_rail(org), self.refresh()) and None)

        text = f"Remove {org} from this computer? Its client is stopped."
        self.desktop.display.ask("TGZR", text, "", "Remove", answered)

    def do_sign_in(self, org: str) -> None:
        self._run(lambda: self.client.sign_in(org), lambda _r: self.refresh())

    def do_sign_out(self, org: str) -> None:
        self._run(lambda: self.client.sign_out(org), lambda _r: self.refresh())

    def do_pin(self, lock_hash: str) -> None:
        self._run(lambda: self.client.pin(lock_hash, True), lambda _r: self.refresh())

    def do_unpin(self, lock_hash: str) -> None:
        self._run(lambda: self.client.pin(lock_hash, False), lambda _r: self.refresh())

    def do_clean_up(self) -> None:
        def done(result: Any) -> None:
            self.desktop.display.tell(f"Removed {len(result['removed'])} environment(s), {size_text(result['freed'])}")
            self.refresh()

        self._run(lambda: self.client.gc(), done)

    def do_set_managed_by(self, org: str) -> None:
        self._run(lambda: self.client.set_managed_by(org or None), lambda _r: self._read_policy())

    def do_approve_index(self, url: str) -> None:
        if "://" not in url:
            self.desktop.display.tell("Give the index's URL: https://…/simple")
            return
        self._run(lambda: self.client.approve(url.strip()), lambda _r: self._read_policy())

    def do_revoke_index(self, url: str) -> None:
        self._run(lambda: self.client.revoke_approval(url), lambda _r: self._read_policy())

    def do_save_settings(self, warm_clients: float, idle_minutes: float, warm_memory_mb: float) -> None:
        values = {
            "warm_clients": min(max(int(warm_clients), 0), 20),
            "idle_minutes": min(max(float(idle_minutes), 0), 24 * 60),
            "warm_memory_mb": min(max(float(warm_memory_mb), 0), 64 * 1024),
        }
        self._run(lambda: self.client.set_client_settings(**values), lambda _r: self._set(settings=values))

"""The Manage view (desktop.md: replaces the launcher's ``--manage`` page):
connections, environments, agent status and desktop settings (V3-D35)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from PySide6.QtWidgets import (
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from tgzr.edge.home_manager import normalize_url

if TYPE_CHECKING:
    from .window import MainWindow

__all__ = ["ManageView", "size_text"]


def size_text(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)


class ManageView(QWidget):
    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        self.window_ = window
        self.client = window.client
        self.tabs = QTabWidget()
        self.tabs.addTab(self._connections(), "Connections")
        self.tabs.addTab(self._environments(), "Environments")
        self.tabs.addTab(self._agent(), "Agent")
        self.tabs.addTab(self._settings(), "Settings")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("<h2>Manage</h2>"))
        lay.addWidget(self.tabs)

    def _run(self, fn: Any, done: Any = None) -> None:
        def callback(result: Any, error: Exception | None) -> None:
            if error is not None:
                QMessageBox.warning(self, "TGZR", str(error))
            elif done is not None:
                done(result)

        self.window_.invoker.run(fn, callback)

    # -- connections --------------------------------------------------------------

    def _connections(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.orgs = QListWidget()
        lay.addWidget(self.orgs)
        row = QHBoxLayout()
        for text, slot in (
            ("Add an org…", self.add_org),
            ("Remove", self.remove_org),
            ("Sign in", lambda: self._signed(True)),
            ("Sign out", lambda: self._signed(False)),
        ):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        lay.addLayout(row)
        return w

    def _selected_org(self) -> str | None:
        item = self.orgs.currentItem()
        return item.data(256) if item else None

    def add_org(self) -> None:
        url, ok = QInputDialog.getText(self, "Add an org", "Org URL (https://…)")
        if not ok or not url.strip():
            return
        try:
            org = normalize_url(url)
        except ValueError as e:
            QMessageBox.warning(self, "TGZR", str(e))
            return
        self.window_.home.add_org(org)
        self.window_.add_rail(org)
        self.refresh()
        self._run(lambda: self.client.sign_in(org), lambda _r: self.window_.select(org))

    def remove_org(self) -> None:
        org = self._selected_org()
        if not org:
            return
        answer = QMessageBox.question(self, "TGZR", f"Remove {org} from this computer? Its client is stopped.")
        if answer != QMessageBox.StandardButton.Yes:
            return

        def work() -> None:
            self.client.stop_client(org)
            self.window_.home.remove_org(org)

        self._run(work, lambda _r: (self.window_.remove_rail(org), self.refresh()))

    def _signed(self, sign_in: bool) -> None:
        org = self._selected_org()
        if org:
            self._run(
                lambda: self.client.sign_in(org) if sign_in else self.client.sign_out(org), lambda _r: self.refresh()
            )

    # -- environments ---------------------------------------------------------------

    def _environments(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.envs = QTableWidget(0, 6)
        self.envs.setHorizontalHeaderLabels(["Hash", "Kind", "Status", "Size", "Last used", "Flags"])
        lay.addWidget(self.envs)
        row = QHBoxLayout()
        for text, slot in (
            ("Refresh", self.refresh),
            ("Pin", lambda: self._pin(True)),
            ("Unpin", lambda: self._pin(False)),
            ("Clean up (GC)", self.gc),
        ):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        lay.addLayout(row)
        return w

    def _pin(self, pinned: bool) -> None:
        item = self.envs.item(self.envs.currentRow(), 0)
        if item is not None:
            lock_hash = item.data(256)
            self._run(lambda: self.client.pin(lock_hash, pinned), lambda _r: self.refresh())

    def gc(self) -> None:
        def done(result: Any) -> None:
            QMessageBox.information(
                self, "TGZR", f"Removed {len(result['removed'])} environment(s), {size_text(result['freed'])}"
            )
            self.refresh()

        self._run(lambda: self.client.gc(), done)

    def _fill_envs(self, rows: list[dict[str, Any]]) -> None:
        self.envs.setRowCount(len(rows))
        for i, r in enumerate(rows):
            flags = ", ".join(f for f in ("pinned", "in_use", "ui") if r.get(f))
            values = [
                r["hash"][:16],
                r.get("kind"),
                r.get("status"),
                size_text(int(r.get("size") or 0)),
                r.get("last_used_at"),
                flags,
            ]
            for j, v in enumerate(values):
                item = QTableWidgetItem(str(v or ""))
                item.setData(256, r["hash"])
                self.envs.setItem(i, j, item)

    # -- agent and settings ----------------------------------------------------------

    def _agent(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.agent_label = QLabel(f"Agent: {self.client.url}")
        self.clients_table = QTableWidget(0, 6)
        self.clients_table.setHorizontalHeaderLabels(["Org", "State", "Memory", "Badge", "UI environment", "Message"])
        lay.addWidget(self.agent_label)
        lay.addWidget(self.clients_table)
        return w

    def _settings(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        self.warm = QSpinBox()
        self.warm.setRange(0, 20)
        self.idle = QDoubleSpinBox()
        self.idle.setRange(0, 24 * 60)
        self.idle.setSuffix(" min")
        self.memory = QDoubleSpinBox()
        self.memory.setRange(0, 64 * 1024)
        self.memory.setSuffix(" MB")
        form.addRow("Warm clients", self.warm)
        form.addRow("Idle timeout", self.idle)
        form.addRow("Warm clients memory", self.memory)
        save = QPushButton("Save")
        save.clicked.connect(self.save_settings)
        form.addRow(save)
        return w

    def save_settings(self) -> None:
        values = {
            "warm_clients": self.warm.value(),
            "idle_minutes": self.idle.value(),
            "warm_memory_mb": self.memory.value(),
        }
        self._run(lambda: self.client.set_client_settings(**values))

    def on_clients(self, rows: list[dict[str, Any]]) -> None:
        self.clients_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            mem = f"{r['memory_mb']:.0f} MB" if r.get("memory_mb") else ""
            values = [
                r.get("name"),
                r.get("state"),
                mem,
                r.get("badge"),
                (r.get("lock_hash") or "")[:12],
                r.get("message"),
            ]
            for j, v in enumerate(values):
                self.clients_table.setItem(i, j, QTableWidgetItem("" if v is None else str(v)))

    def refresh(self) -> None:
        self.orgs.clear()
        for org in self.window_.home.orgs():
            item = QListWidgetItem(f"{org.name}  —  {org.url}")
            item.setData(256, org.url)
            self.orgs.addItem(item)

        def settings(s: Any) -> None:
            self.warm.setValue(int(s["warm_clients"]))
            self.idle.setValue(float(s["idle_minutes"]))
            self.memory.setValue(float(s["warm_memory_mb"]))

        self._run(self.client.environments, self._fill_envs)
        self._run(self.client.client_settings, settings)
        self._run(self.client.clients, self.on_clients)

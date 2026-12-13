"""A run the agent started, as the Processes app shows it and gives it to actions (V3-D61).

No NiceGUI here: an action package (``tgzr.edge.actions``) contributing to the app's
``processes.process`` context imports :class:`Run` to read its item::

    @action("open_log", title="Open the log", contexts=["processes.process"], item=Run)
    def open_log(ctx: ActionCtx) -> None:
        run: Run = ctx.item
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

__all__ = ["Run", "Status", "describe", "duration_text", "state_of"]

Status = Literal["running", "ended", "failed", "killed"]


def describe(run: dict[str, Any]) -> str:
    """What a run is, for people: its label (app, version, files), else its command. Its
    editable packages are not part of it (:attr:`Run.editable`)."""
    label = run.get("label") or {}
    if label.get("app"):
        parts = [label["app"], label.get("version", "")]
        text = " ".join(p for p in parts if p)
        return f"{text}: {label['files']}" if label.get("files") else text
    if run.get("entry"):
        return f"entry {run['entry']}"
    argv = run.get("argv") or []
    return " ".join(str(a) for a in argv[:3]) + (" ..." if len(argv) > 3 else "")


def state_of(run: dict[str, Any]) -> str:
    if run.get("alive"):
        return "running"
    if run.get("terminated"):
        return "killed"
    code = run.get("exit_code")
    if code is None:
        return "ended"
    return "finished" if code == 0 else f"exit code {code}"


def _time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        t = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def duration_text(seconds: float) -> str:
    """``45 s``, ``3 min 12 s``, ``2 h 05 min``."""
    s = max(0, int(seconds))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min {s % 60:02d} s"
    return f"{s // 3600} h {(s % 3600) // 60:02d} min"


RESULT_LIMIT = 5_000_000  # bytes of a result file shown (larger: its size and path)


@dataclass(frozen=True)
class RunResult:
    """A run's result: ``kind`` ``"json"`` (``value`` parsed), ``"text"`` (not JSON: ``text``)
    or ``"too_large"`` (``text`` says its size and path)."""

    kind: Literal["json", "text", "too_large"]
    value: Any
    text: str

    def summary(self) -> str:
        """One line for the collapsed result: what it holds."""
        if self.kind != "json":
            first = self.text.strip().splitlines()[0] if self.text.strip() else "empty"
            return first if len(first) <= 80 else first[:80] + " ..."
        v = self.value
        if isinstance(v, dict):
            return f"{len(v)} key{'s' * (len(v) != 1)}: {', '.join(list(v)[:5])}{' ...' * (len(v) > 5)}"
        if isinstance(v, list):
            return f"{len(v)} item{'s' * (len(v) != 1)}"
        shown = json.dumps(v)
        return shown if len(shown) <= 80 else shown[:80] + " ..."


@dataclass(frozen=True)
class Run:
    """One run, from the agent's record (``GET /processes``)."""

    id: str
    org: str = ""
    entity_id: str = ""
    argv: tuple[str, ...] = ()
    label: dict[str, str] = field(default_factory=dict[str, str])
    pid: int | None = None
    started_at: str = ""
    ended_at: str | None = None
    exit_code: int | None = None
    alive: bool = False
    terminated: bool = False
    entry: str | None = None
    output: str | None = None  # the output file on this computer
    result: str | None = None  # the file its entry may write its result to (TGZR_RUN_RESULT)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Run:
        return cls(
            id=str(data["id"]),
            org=str(data.get("org") or ""),
            entity_id=str(data.get("entity_id") or ""),
            argv=tuple(str(a) for a in data.get("argv") or ()),
            label={str(k): str(v) for k, v in (data.get("label") or {}).items()},
            pid=data.get("pid"),
            started_at=str(data.get("started_at") or ""),
            ended_at=data.get("ended_at"),
            exit_code=data.get("exit_code"),
            alive=bool(data.get("alive")),
            terminated=bool(data.get("terminated")),
            entry=data.get("entry"),
            output=data.get("output"),
            result=data.get("result"),
        )

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "org": self.org,
            "entity_id": self.entity_id,
            "argv": list(self.argv),
            "label": dict(self.label),
            "pid": self.pid,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "exit_code": self.exit_code,
            "alive": self.alive,
            "terminated": self.terminated,
            "entry": self.entry,
            "output": self.output,
            "result": self.result,
        }

    @property
    def title(self) -> str:
        return describe(self.to_json())

    @property
    def editable(self) -> list[str]:
        """The editable packages it was started with (Native Apps, this computer only)."""
        return [e.strip() for e in self.label.get("editable", "").split(",") if e.strip()]

    @property
    def status(self) -> Status:
        if self.alive:
            return "running"
        if self.terminated:
            return "killed"
        return "failed" if self.exit_code not in (None, 0) else "ended"

    @property
    def state(self) -> str:
        return state_of(self.to_json())

    def duration(self, now: datetime | None = None) -> float | None:
        """Seconds it ran (so far, while it runs); None when the times are unknown."""
        start = _time(self.started_at)
        end = _time(self.ended_at) if not self.alive else (now or datetime.now(UTC))
        if start is None or end is None:
            return None
        return (end - start).total_seconds()

    def result_value(self, limit: int = RESULT_LIMIT) -> RunResult | None:
        """What the run wrote to its result file, parsed when it is JSON; None when it wrote
        nothing (blocking: a file read). A file over ``limit`` bytes is not read."""
        if not self.result:
            return None
        path = Path(self.result)
        try:
            size = path.stat().st_size
            if size > limit:
                return RunResult("too_large", None, f"{size / 1_000_000:.1f} MB, at {path}")
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        try:
            return RunResult("json", json.loads(text), text)
        except ValueError:
            return RunResult("text", None, text)

    @property
    def started_text(self) -> str:
        t = _time(self.started_at)
        return t.astimezone().strftime("%Y-%m-%d %H:%M:%S") if t is not None else "unknown"

"""Running uv: finding it, running it to completion (:func:`run`), or
streaming its output line by line to a callback (:func:`stream`)."""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Literal

log = logging.getLogger(__name__)

ENV_UV = "TGZR_UV"


class UvNotFound(Exception):
    pass


def _bundled_uv() -> str | None:
    """The uv installed with this package (the ``uv`` distribution), if any."""
    try:
        from uv import find_uv_bin
    except ImportError:
        return None
    try:
        return find_uv_bin()
    except FileNotFoundError:
        return None


def uv_executable() -> str:
    """The uv to run: ``TGZR_UV`` (an explicit path), else the uv installed
    with this package, else ``uv`` on ``PATH``."""
    explicit = os.environ.get(ENV_UV)
    if explicit:
        if not Path(explicit).is_file():
            raise UvNotFound(f"{ENV_UV}={explicit} is not a file")
        return explicit
    uv = _bundled_uv() or shutil.which("uv")
    if not uv:
        raise UvNotFound(
            f"uv not found: set {ENV_UV}, install the 'uv' package beside this one, "
            "or put uv on PATH (https://docs.astral.sh/uv/)"
        )
    return uv


def run(cmd: list[str], cwd: Path | None = None, *, input: str | None = None) -> subprocess.CompletedProcess:
    """Run a command, capturing text output; never raises on a non-zero exit."""
    return subprocess.run(cmd, cwd=cwd, input=input, capture_output=True, text=True)


# -- streaming -----------------------------------------------------------------------


class UvEventKind(StrEnum):
    PROGRESS = "progress"  # "Resolved 3 packages in 2ms", "Using CPython 3.12.3", ...
    CHANGE = "change"  # " + pkg==1.0", " - pkg==0.9", " ~ pkg==1.0"
    WARNING = "warning"  # "warning: ..." and its indented continuation lines
    ERROR = "error"  # "error: ...", "  × ..." and their continuation lines
    OUTPUT = "output"  # stdout of the command (e.g. a program run with ``uv run``)


@dataclass(frozen=True)
class UvEvent:
    """One line of output of a running uv command."""

    kind: UvEventKind
    line: str
    stream: Literal["stdout", "stderr"]


UvCallback = Callable[[UvEvent], None]


@dataclass(frozen=True)
class UvResult:
    """A finished command: its exit code and its whole output."""

    cmd: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    def error_message(self) -> str:
        """uv's error lines, else its whole stderr (or stdout)."""
        lines = self.stderr.splitlines()
        start = next((i for i, line in enumerate(lines) if _ERROR.match(line)), None)
        text = "\n".join(lines[start:]) if start is not None else self.stderr
        return text.strip() or self.stdout.strip() or f"uv exited with {self.returncode}"


_CHANGE = re.compile(r"^ [+\-~] \S")
_ERROR = re.compile(r"^(error:|\s*×)")
_WARNING = re.compile(r"^warning:")


def classify(line: str, previous: UvEventKind | None = None) -> UvEventKind:
    """The kind of a line uv wrote to stderr. ``previous`` is the kind of the
    line before it: indented lines continue a warning or an error."""
    if _CHANGE.match(line):
        return UvEventKind.CHANGE
    if _ERROR.match(line):
        return UvEventKind.ERROR
    if _WARNING.match(line):
        return UvEventKind.WARNING
    if previous is not None and previous in (UvEventKind.ERROR, UvEventKind.WARNING) and line[:1].isspace():
        return previous
    return UvEventKind.PROGRESS


def stream(
    cmd: Sequence[str],
    cwd: Path | None = None,
    *,
    on_event: UvCallback | None = None,
    stdout_events: bool = True,
    env: dict[str, str | None] | None = None,
) -> UvResult:
    """Run ``cmd`` (stdin closed, colors off) and call ``on_event`` for each
    line it writes, as it writes it. Lines of stdout are sent as
    :attr:`UvEventKind.OUTPUT` unless ``stdout_events`` is false (for machine
    output such as JSON, read from the result). ``on_event`` runs in reader
    threads, one call at a time; an exception it raises is logged and ignored
    so uv is never left blocked on a full pipe. ``env`` overrides the
    environment (``None`` unsets a variable). Never raises on a non-zero exit."""
    full_env = {**os.environ, "NO_COLOR": "1"}
    for key, value in (env or {}).items():
        if value is None:
            full_env.pop(key, None)
        else:
            full_env[key] = value
    proc = subprocess.Popen(
        list(cmd),
        cwd=cwd,
        env=full_env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    emit_lock = threading.Lock()
    collected: dict[str, list[str]] = {"stdout": [], "stderr": []}

    def emit(event: UvEvent) -> None:
        if on_event is None:
            return
        with emit_lock:
            try:
                on_event(event)
            except Exception:
                log.exception("uv event callback failed on %r", event)

    def read(name: Literal["stdout", "stderr"]) -> None:
        pipe = proc.stdout if name == "stdout" else proc.stderr
        assert pipe is not None
        previous: UvEventKind | None = None
        for raw in pipe:
            collected[name].append(raw)
            line = raw.rstrip("\r\n")
            if name == "stdout":
                if stdout_events:
                    emit(UvEvent(UvEventKind.OUTPUT, line, "stdout"))
                continue
            previous = classify(line, previous)
            emit(UvEvent(previous, line, "stderr"))
        pipe.close()

    readers = [threading.Thread(target=read, args=(name,), daemon=True) for name in ("stdout", "stderr")]
    for t in readers:
        t.start()
    for t in readers:
        t.join()
    returncode = proc.wait()
    return UvResult(tuple(cmd), returncode, "".join(collected["stdout"]), "".join(collected["stderr"]))

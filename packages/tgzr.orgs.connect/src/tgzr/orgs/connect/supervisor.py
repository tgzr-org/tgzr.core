"""The minimal reactor supervisor shared by the org and the agent (headless-and-farm.md
"Running reactors", V3-D55).

It runs the reactors it is given and **never** does more (no multiple instances, placement,
resource limits or routing: the exports are for those):

* each reactor runs as ``uvx [--index <index>] --from <package>==<version> <script> run``
  in its own folder (state, dead letters, ``output.log``);
* its token comes from a file the supervisor rewrites well before the token expires
  (``TGZR_REACTOR_TOKEN_FILE``, mode 0600): no secret ever reaches the reactor;
* a reactor that exits is started again with a backoff (up to a minute); one removed from
  the list is stopped; one whose version changed is restarted with the new version.

``list_reactors`` and ``mint`` are the runtime's: the org reads its declarations and mints
tokens itself (``placement: org``); a host asks the org with its credential (``lan``).
"""

from __future__ import annotations

import logging
import os
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

__all__ = ["Supervised", "Supervisor"]

log = logging.getLogger("tgzr.orgs.connect.supervisor")


@dataclass(frozen=True)
class Supervised:
    name: str
    package: str
    version: str = ""
    script: str = ""


@dataclass
class _Running:
    spec: Supervised
    popen: subprocess.Popen[bytes] | None = None
    started_at: float = 0.0
    failures: int = 0
    next_start: float = 0.0
    token_at: float = 0.0
    token_ttl: float = 0.0
    log_file: object = field(default=None, repr=False)


class Supervisor:
    def __init__(
        self,
        org_url: str,
        list_reactors: Callable[[], Sequence[Supervised]],
        mint: Callable[[str], tuple[str, float]],
        workdir: Path,
        *,
        index: str = "",
        command: Callable[[Supervised], list[str]] | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        """``mint(name)`` returns a token and its lifetime in seconds."""
        self.org_url = org_url
        self.list_reactors = list_reactors
        self.mint = mint
        self.workdir = Path(workdir)
        self.index = index
        self.command = command or self._uvx
        self.env = dict(env or {})
        self.running: dict[str, _Running] = {}

    def _uvx(self, spec: Supervised) -> list[str]:
        cmd = ["uvx"]
        if self.index:
            cmd += ["--index", self.index]
        cmd += ["--from", f"{spec.package}=={spec.version}" if spec.version else spec.package]
        return [*cmd, spec.script or spec.package, "run"]

    def folder(self, name: str) -> Path:
        return self.workdir / name

    def _write_token(self, r: _Running, now: float) -> None:
        token, ttl = self.mint(r.spec.name)
        path = self.folder(r.spec.name) / "token"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(token, encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
        r.token_at, r.token_ttl = now, ttl

    def _start(self, r: _Running, now: float) -> None:
        folder = self.folder(r.spec.name)
        folder.mkdir(parents=True, exist_ok=True)
        self._write_token(r, now)
        env = {
            **os.environ,
            **self.env,
            "TGZR_REACTOR_ORG_URL": self.org_url,
            "TGZR_REACTOR_NAME": r.spec.name,
            "TGZR_REACTOR_REACTOR_VERSION": r.spec.version,
            "TGZR_REACTOR_TOKEN_FILE": str(folder / "token"),
            "TGZR_REACTOR_STATE_FILE": str(folder / "reactor-state.json"),
            "TGZR_REACTOR_DEAD_LETTER_FILE": str(folder / "reactor-dead-letters.json"),
        }
        for k in ("TGZR_REACTOR_CLIENT_ID", "TGZR_REACTOR_CLIENT_SECRET"):
            env.pop(k, None)
        out = open(folder / "output.log", "ab")  # noqa: SIM115 - handed to the child
        try:
            r.popen = subprocess.Popen(
                self.command(r.spec),
                cwd=folder,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.STDOUT,
            )
        finally:
            out.close()
        r.started_at = now
        log.info("reactor %s started (%s %s)", r.spec.name, r.spec.package, r.spec.version or "newest")

    def _stop(self, r: _Running) -> None:
        if r.popen is not None and r.popen.poll() is None:
            r.popen.terminate()
            try:
                r.popen.wait(10)
            except subprocess.TimeoutExpired:
                r.popen.kill()
                r.popen.wait()
        r.popen = None

    def step(self, now: float | None = None) -> None:
        """One reconciliation: start, stop, restart, refresh tokens."""
        now = time.monotonic() if now is None else now
        try:
            wanted = {s.name: s for s in self.list_reactors()}
        except Exception as e:  # noqa: BLE001 - the org is restarting: keep what runs
            log.warning("could not read the reactors to run: %s", e)
            wanted = {n: r.spec for n, r in self.running.items()}
        for name in list(self.running):
            r = self.running[name]
            if name not in wanted or wanted[name] != r.spec:
                self._stop(r)
                del self.running[name]
                log.info("reactor %s stopped (%s)", name, "removed" if name not in wanted else "changed")
        for name, spec in wanted.items():
            r = self.running.setdefault(name, _Running(spec))
            try:
                if r.popen is not None and r.popen.poll() is not None:
                    code = r.popen.returncode
                    r.popen = None
                    r.failures = r.failures + 1 if now - r.started_at < 60 else 1
                    r.next_start = now + min(60.0, 2.0 ** min(r.failures, 6))
                    log.warning("reactor %s exited with %s; restarting in %.0f s", name, code, r.next_start - now)
                if r.popen is None and now >= r.next_start:
                    self._start(r, now)
                elif r.popen is not None and now - r.token_at > r.token_ttl / 3:
                    self._write_token(r, now)
            except Exception as e:  # noqa: BLE001 - one reactor must not stop the others
                log.error("reactor %s: %s", name, e)
                r.next_start = now + 30

    def run(self, stop: threading.Event, every: float = 5.0) -> None:
        try:
            while not stop.is_set():
                self.step()
                stop.wait(every)
        finally:
            for r in self.running.values():
                self._stop(r)

"""Service definitions for a declared reactor (headless-and-farm.md "Running reactors").

tgzr controls (declarations, identity, health); deployment tools execute. For
studio infrastructure, ``tgzr.orgs.org reactors export --format
compose|systemd|winsw NAME`` writes a ready-to-use definition running::

    uvx [--index <index>] --from <package>==<version> <script> run

with the reactor's settings (``TGZR_REACTOR_ORG_URL``, ``..._CLIENT_ID``, the
state and dead-letter files). The client secret is never written here: it goes
in an environment file (compose, systemd) or the service's environment
(WinSW) that the administrator fills in.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Literal
from xml.sax.saxutils import escape, quoteattr

__all__ = ["FORMATS", "ReactorRun", "export"]

Format = Literal["compose", "systemd", "winsw"]
FORMATS: tuple[str, ...] = ("compose", "systemd", "winsw")


@dataclass(frozen=True)
class ReactorRun:
    """What runs a declared reactor."""

    name: str
    package: str
    version: str
    org_url: str
    client_id: str = ""
    script: str = ""  # the package's console script (default: the package name)
    index: str = ""  # the package index (default: uv's)

    @property
    def command(self) -> list[str]:
        cmd = ["uvx"]
        if self.index:
            cmd += ["--index", self.index]
        cmd += ["--from", f"{self.package}=={self.version}" if self.version else self.package]
        cmd += [self.script or self.package, "run"]
        return cmd

    def environment(self, data_dir: str) -> dict[str, str]:
        env = {
            "TGZR_REACTOR_ORG_URL": self.org_url,
            "TGZR_REACTOR_STATE_FILE": f"{data_dir}/reactor-state.json",
            "TGZR_REACTOR_DEAD_LETTER_FILE": f"{data_dir}/reactor-dead-letters.json",
        }
        if self.client_id:
            env["TGZR_REACTOR_CLIENT_ID"] = self.client_id
        return env

    @property
    def slug(self) -> str:
        return "tgzr-reactor-" + "".join(c if c.isalnum() or c in "-_" else "-" for c in self.name.lower())


def _compose(run: ReactorRun) -> str:
    env = run.environment("/data")
    lines = [
        f"# tgzr reactor {run.name}: {run.package} {run.version}",
        f"# Put TGZR_REACTOR_CLIENT_SECRET=<the service's secret> in {run.slug}.env next to this file.",
        "services:",
        f"  {run.slug}:",
        "    image: ghcr.io/astral-sh/uv:python3.12-bookworm-slim",
        f"    command: {json.dumps(run.command)}",
        "    environment:",
        *[f"      {k}: {json.dumps(v)}" for k, v in env.items()],
        "      UV_CACHE_DIR: /data/.uv-cache",
        "    env_file:",
        f"      - {run.slug}.env",
        "    volumes:",
        f"      - {run.slug}-data:/data",
        "    restart: unless-stopped",
        "volumes:",
        f"  {run.slug}-data: {{}}",
    ]
    return "\n".join(lines) + "\n"


def _systemd(run: ReactorRun) -> str:
    data = f"/var/lib/{run.slug}"
    env = run.environment(data)
    quoted = " ".join(arg if " " not in arg else f'"{arg}"' for arg in run.command)
    lines = [
        f"# tgzr reactor {run.name}: {run.package} {run.version}",
        f"# Install as /etc/systemd/system/{run.slug}.service; put TGZR_REACTOR_CLIENT_SECRET=<the service's secret>",
        f"# in /etc/{run.slug}.env (mode 0600). uvx must be on the service's PATH.",
        "[Unit]",
        f"Description=tgzr reactor {run.name}",
        "Wants=network-online.target",
        "After=network-online.target",
        "",
        "[Service]",
        "Type=simple",
        "DynamicUser=yes",
        f"StateDirectory={run.slug}",
        f"WorkingDirectory={data}",
        *[f'Environment="{k}={v}"' for k, v in env.items()],
        f"Environment=UV_CACHE_DIR={data}/.uv-cache",
        f"EnvironmentFile=/etc/{run.slug}.env",
        f"ExecStart=/usr/bin/env {quoted}",
        "Restart=on-failure",
        "RestartSec=10",
        "",
        "[Install]",
        "WantedBy=multi-user.target",
    ]
    return "\n".join(lines) + "\n"


def _winsw(run: ReactorRun) -> str:
    env = run.environment("%BASE%\\data")
    args = " ".join(arg if " " not in arg else f'"{arg}"' for arg in run.command[1:])
    lines = [
        "<!-- tgzr reactor " + escape(f"{run.name}: {run.package} {run.version}") + " -->",
        "<!-- Set TGZR_REACTOR_CLIENT_SECRET in the service's environment (not in this file). -->",
        "<service>",
        f"  <id>{escape(run.slug)}</id>",
        f"  <name>{escape('tgzr reactor ' + run.name)}</name>",
        f"  <description>{escape(f'{run.package} {run.version}, a tgzr reactor')}</description>",
        "  <executable>uvx</executable>",
        f"  <arguments>{escape(args)}</arguments>",
        "  <workingdirectory>%BASE%\\data</workingdirectory>",
        *[f"  <env name={quoteattr(k)} value={quoteattr(v)}/>" for k, v in env.items()],
        '  <onfailure action="restart" delay="10 sec"/>',
        '  <log mode="roll-by-size"/>',
        "</service>",
    ]
    return "\n".join(lines) + "\n"


def export(run: ReactorRun, fmt: str) -> str:
    """The service definition of ``run`` in ``fmt`` (compose, systemd or winsw)."""
    if fmt == "compose":
        return _compose(run)
    if fmt == "systemd":
        return _systemd(run)
    if fmt == "winsw":
        return _winsw(run)
    raise ValueError(f"unknown format {fmt!r}: choose {', '.join(FORMATS)}")

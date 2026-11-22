"""``HomeManager``: one (home, org, client), as a running client or a plugin sees it."""

from __future__ import annotations

import json
import os
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from filelock import FileLock
from tgzr.edge.home_manager.errors import MissingEnv
from tgzr.edge.home_manager.home import ClientChain, Home, InstanceInfo, OrgHome
from tgzr.edge.home_manager.paths import (
    ENV_CLIENT,
    ENV_HOME,
    ENV_LAUNCHER,
    ENV_ORG,
    closest_env_file,
    parse_launcher_command,
)


class HomeManager:
    """Opens ``home`` (raises ``NotAHome``) and its record of ``org_url``
    (raises ``UnknownOrg``); the client chain may not exist yet."""

    def __init__(self, home: Home | Path, org_url: str, client_slug: str) -> None:
        self.home = home if isinstance(home, Home) else Home.open(home)
        self.org: OrgHome = self.home.org(org_url)
        self.client: ClientChain = self.org.client(client_slug)

    def __repr__(self) -> str:
        return f"HomeManager({str(self.home.path)!r}, {self.org.url!r}, {self.client.slug!r})"

    @classmethod
    def from_env(cls) -> HomeManager:
        """From ``TGZR_HOME``, ``TGZR_ORG`` and ``TGZR_CLIENT``; raises
        :class:`MissingEnv` naming every one that is not set."""
        values = {k: os.environ.get(k, "").strip() for k in (ENV_HOME, ENV_ORG, ENV_CLIENT)}
        missing = [k for k, v in values.items() if not v]
        if missing:
            raise MissingEnv(f"{', '.join(missing)} not set: start the client through tgzr.edge.launcher, or set them")
        return cls(Path(values[ENV_HOME]), values[ENV_ORG], values[ENV_CLIENT])

    @property
    def env_file(self) -> Path | None:
        """The closest ``.env`` for the client (its chain folder up to the home)."""
        focus = self.client.path if self.client.path.is_dir() else self.org.path
        return closest_env_file(focus, self.home.path)

    def running_venv_number(self) -> int | None:
        """The number of the chain venv this process runs from, if it does."""
        prefix = Path(sys.prefix).absolute()
        if prefix.parent == self.client.path and prefix.name.isdigit():
            return int(prefix.name)
        return None

    def report_ready(
        self, url: str | None = None, *, port: int | None = None, link_secret: str | None = None
    ) -> InstanceInfo:
        """Write the ready signal for this process. ``url``: a one-time link
        to its UI, for the process that started it; ``port`` and
        ``link_secret``: how to ask it for more (see ``InstanceInfo``)."""
        try:
            client_version = version(self.client.spec.package if self.client.spec else self.client.slug)
        except PackageNotFoundError:
            client_version = ""
        n = self.running_venv_number()
        return self.client.report_ready(
            os.getpid(),
            n if n is not None else self.client.current_number(),
            client_version,
            url,
            port=port,
            link_secret=link_secret,
        )

    def file_lock(self, name: str) -> FileLock:
        return self.org.file_lock(name)

    def launcher_command(self) -> list[str] | None:
        """``TGZR_LAUNCHER``, else the launcher recorded in ``tgzr_home.json``."""
        env = os.environ.get(ENV_LAUNCHER, "").strip()
        if env:
            return parse_launcher_command(env)
        return self.home.launcher_command

    def subprocess_env(self) -> dict[str, str]:
        """The ``TGZR_*`` variables to give a child process."""
        env = {ENV_HOME: str(self.home.path), ENV_ORG: self.org.url, ENV_CLIENT: self.client.slug}
        cmd = self.launcher_command()
        if cmd:
            env[ENV_LAUNCHER] = json.dumps(cmd)
        return env

"""Where client apps keep this computer's data for an org: ``<home>/orgs/<slug>/apps``.

One rule for the client (``ClientRuntime.apps_dir``) and for scripts and native apps, which get
the home in ``TGZR_HOME`` from the agent (V3-D63).
"""

from __future__ import annotations

import os
import urllib.parse
from collections.abc import Mapping
from pathlib import Path

__all__ = ["ENV_HOME", "NoHome", "home_from_env", "org_apps_dir", "org_slug"]

ENV_HOME = "TGZR_HOME"


class NoHome(LookupError):
    """No tgzr home is known in this process."""


def org_slug(org_url: str) -> str:
    """The org's folder name in the home: its host and port."""
    return urllib.parse.urlparse(org_url).netloc.replace(":", "_") or "org"


def org_apps_dir(home: Path, org_url: str) -> Path:
    """Where the apps keep their files for ``org_url``: ``<home>/orgs/<slug>/apps``."""
    return home / "orgs" / org_slug(org_url) / "apps"


def home_from_env(environ: Mapping[str, str] | None = None) -> Path:
    """The home the agent gave this process (``TGZR_HOME``); raises :class:`NoHome`."""
    env = os.environ if environ is None else environ
    home = env.get(ENV_HOME, "")
    if not home:
        raise NoHome(f"no tgzr home in this process ({ENV_HOME} is not set): start it with the agent (tgzr run)")
    return Path(home).expanduser()

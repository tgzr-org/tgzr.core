"""Where client apps keep their files for an org, in the home:

* a person's: ``<home>/orgs/<slug>/people/<person>/apps`` (:func:`person_apps_dir`). People may
  share a home: nobody finds there what somebody else kept, a password least of all;
* this computer's: ``<home>/orgs/<slug>/apps`` (:func:`org_apps_dir`), only for what is nobody's:
  where a program is installed.

One rule for the client (``ClientRuntime.apps_dir``, ``computer_apps_dir``) and for scripts and
native apps, which get the home in ``TGZR_HOME`` from the agent (V3-D63).
"""

from __future__ import annotations

import os
import urllib.parse
from collections.abc import Mapping
from pathlib import Path

__all__ = ["ENV_HOME", "NoHome", "home_from_env", "org_apps_dir", "org_slug", "person_apps_dir"]

ENV_HOME = "TGZR_HOME"


class NoHome(LookupError):
    """No tgzr home is known in this process."""


def org_slug(org_url: str) -> str:
    """The org's folder name in the home: its host and port."""
    return urllib.parse.urlparse(org_url).netloc.replace(":", "_") or "org"


def org_apps_dir(home: Path, org_url: str) -> Path:
    """Where the apps keep what belongs to the computer, whoever is signed in to ``org_url``:
    ``<home>/orgs/<slug>/apps``. Never a person's data: :func:`person_apps_dir`."""
    return home / "orgs" / org_slug(org_url) / "apps"


def person_apps_dir(home: Path, org_url: str, person: str) -> Path:
    """Where the apps keep the files of ``person`` (:func:`tgzr.orgs.connect.person_of`) for
    ``org_url``: ``<home>/orgs/<slug>/people/<person>/apps``."""
    if not person.isalnum():
        raise ValueError(f"not a person's key: {person!r}")
    return home / "orgs" / org_slug(org_url) / "people" / person / "apps"


def home_from_env(environ: Mapping[str, str] | None = None) -> Path:
    """The home the agent gave this process (``TGZR_HOME``); raises :class:`NoHome`."""
    env = os.environ if environ is None else environ
    home = env.get(ENV_HOME, "")
    if not home:
        raise NoHome(f"no tgzr home in this process ({ENV_HOME} is not set): start it with the agent (tgzr run)")
    return Path(home).expanduser()

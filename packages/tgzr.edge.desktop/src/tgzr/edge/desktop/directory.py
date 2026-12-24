"""The TGZR org directory (tgzr.www.org_index): the org a fresh home connects to.

When the desktop creates a home and no org is given (no ``--org``, no link), it marks the home
as waiting for its default org (:attr:`Home.default_org_pending`). The next start (this one
included) reads ``GET /v1/default-org`` once and adds that org to the home. The answer may be
"no default org"; then the home starts without one, as before. Any answer clears the mark;
a failed read keeps it, so the start after tries again:

- the window shows the error in a dialog and opens Manage's "Add an org";
- ``--headless`` and ``--web`` print it and exit with 1.

``TGZR_ORG_DIRECTORY`` names another directory (development, tests).
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from tgzr.edge.home_manager import Home
from tgzr.edge.home_manager.paths import normalize_url

from ._version import __version__

DIRECTORY_URL = "https://directory.public.tgzr.net"
DIRECTORY_ENV = "TGZR_ORG_DIRECTORY"
FORMAT = 1
TIMEOUT = 10.0


class DirectoryError(Exception):
    """The org directory could not give the default org."""


def directory_url() -> str:
    return (os.environ.get(DIRECTORY_ENV) or DIRECTORY_URL).rstrip("/")


def fetch_default_org(base: str | None = None, timeout: float = TIMEOUT) -> str | None:
    """The directory's default org URL, ``None`` when it has none. Raises :class:`DirectoryError`."""
    url = f"{base or directory_url()}/v1/default-org"
    request = urllib.request.Request(
        url, headers={"Accept": "application/json", "User-Agent": f"tgzr-desktop/{__version__}"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            answer: Any = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise DirectoryError(f"the org directory ({url}) answered HTTP {e.code}") from None
    except (urllib.error.URLError, OSError) as e:
        reason = getattr(e, "reason", e)
        raise DirectoryError(f"could not reach the org directory ({url}): {reason}") from None
    except ValueError:
        raise DirectoryError(f"the org directory ({url}) did not answer JSON") from None
    if not isinstance(answer, dict) or answer.get("format") != FORMAT:
        found = answer.get("format") if isinstance(answer, dict) else None
        raise DirectoryError(
            f"the org directory ({url}) answers format {found!r}; this tgzr reads format {FORMAT}: update tgzr"
        )
    org = answer.get("org")
    if org is None:
        return None
    org_url = org.get("url") if isinstance(org, dict) else None
    if not isinstance(org_url, str) or not org_url.startswith("https://"):
        raise DirectoryError(f"the org directory ({url}) gave no https org URL: {org!r}")
    try:
        return normalize_url(org_url)
    except ValueError as e:
        raise DirectoryError(f"the org directory ({url}) gave a bad org URL: {e}") from None


def resolve_default_org(home: Home, fetch: Callable[[], str | None] | None = None) -> str | None:
    """Add the directory's default org to a home that waits for it; the org added, if any.
    Raises :class:`DirectoryError` (the home keeps waiting)."""
    if not home.default_org_pending:
        return None
    if home.orgs():  # it got an org another way (Manage, --org, a link)
        home.default_org_pending = False
        return None
    org = (fetch or fetch_default_org)()
    if org:
        home.add_org(org)
    home.default_org_pending = False
    return org

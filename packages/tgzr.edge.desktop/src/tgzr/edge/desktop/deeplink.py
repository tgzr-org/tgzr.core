"""``tgzr://`` deep links (desktop.md "Deep links").

* ``tgzr://<org>/<app>/<page>``: open a page of an org's client;
* ``tgzr://<org>/context/<entity id>[?run=<dcc>]``: select a context and
  optionally start a DCC in it;
* ``tgzr://<org>``: just show the org.

Any of them takes ``?window=new``: the org opens in its own window (a pop-out)
instead of the main window's view.

``<org>`` is the org URL's host (and port), as the rail knows it. Orgs are
served over https; a known org of the home is matched by host first, so an
``http://`` development org works too. An unknown loopback host (``localhost``,
``127.0.0.1``, ``[::1]``) is taken as ``http://``: a development org on this machine,
where TLS is the reverse proxy's business.
"""

from __future__ import annotations

import ipaddress
import urllib.parse
from collections.abc import Iterable
from dataclasses import dataclass

__all__ = ["DeepLink", "DeepLinkError", "allowed_navigation", "clipboard_allowed", "origin_of", "parse_link"]

SCHEME = "tgzr"


def is_loopback(netloc: str) -> bool:
    """``localhost``, ``127.0.0.1``, ``[::1]`` (with or without a port)."""
    host = urllib.parse.urlsplit(f"//{netloc}").hostname or ""
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class DeepLinkError(ValueError):
    pass


@dataclass(frozen=True)
class DeepLink:
    host: str  # host[:port] of the org
    kind: str  # "org" | "page" | "context"
    app: str = ""
    page: str = ""
    entity_id: str = ""
    run: str = ""
    new_window: bool = False  # ?window=new: open in its own window

    def org_url(self, known: Iterable[str] = ()) -> str:
        """The org URL: a known org with this host, else ``https://<host>`` (``http://``
        for a loopback host: a development org on this machine)."""
        for url in known:
            if urllib.parse.urlsplit(url).netloc.lower() == self.host.lower():
                return url.rstrip("/")
        return f"{'http' if is_loopback(self.host) else 'https'}://{self.host}"

    def client_path(self) -> str:
        """Where the org's client view goes (CLIENT_PROTOCOL.md 3)."""
        if self.kind == "page":
            path = "/" + urllib.parse.quote(self.app, safe="")
            return path + ("/" + urllib.parse.quote(self.page, safe="/") if self.page else "")
        if self.kind == "context":
            path = "/_tgzr/context/" + urllib.parse.quote(self.entity_id, safe="")
            return path + ("?" + urllib.parse.urlencode({"run": self.run}) if self.run else "")
        return "/"


def parse_link(link: str) -> DeepLink:
    parts = urllib.parse.urlsplit(link.strip())
    if parts.scheme.lower() != SCHEME:
        raise DeepLinkError(f"not a tgzr:// link: {link!r}")
    if not parts.netloc:
        raise DeepLinkError(f"no org in {link!r} (tgzr://<org>/...)")
    segments = [urllib.parse.unquote(s) for s in parts.path.split("/") if s]
    query = urllib.parse.parse_qs(parts.query)
    new_window = (query.get("window") or [""])[0] == "new"
    if not segments:
        return DeepLink(parts.netloc, "org", new_window=new_window)
    if segments[0] == "context":
        if len(segments) != 2:
            raise DeepLinkError(f"expected tgzr://<org>/context/<entity id>, got {link!r}")
        run = (query.get("run") or [""])[0]
        return DeepLink(parts.netloc, "context", entity_id=segments[1], run=run, new_window=new_window)
    return DeepLink(parts.netloc, "page", app=segments[0], page="/".join(segments[1:]), new_window=new_window)


def origin_of(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}".lower()


def allowed_navigation(client_origin: str, url: str) -> bool:
    """A view may only load its own client's origin (and blank/data pages)."""
    scheme = urllib.parse.urlsplit(url).scheme.lower()
    if scheme in ("about", "data", "blob"):
        return True
    return bool(client_origin) and origin_of(url) == client_origin.lower()


def clipboard_allowed(client_origin: str, origin: str) -> bool:
    """A page may use the clipboard (Copy buttons: ``navigator.clipboard``) only on its own
    client's origin: Qt WebEngine asks for the permission, and an unanswered request never
    copies anything."""
    return bool(client_origin) and origin_of(origin) == client_origin.lower().rstrip("/")

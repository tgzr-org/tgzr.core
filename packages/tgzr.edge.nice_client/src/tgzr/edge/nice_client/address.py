"""A page's address without drawing the page again (client API 3.4).

A page that changes what it shows in place (the Entity Browser's selection) puts it in the
address, so that Back and the app switcher return to it and a copied link opens on it::

    from tgzr.edge.nice_client.address import push_address

    push_address(app.url(f"/?entity={row.id}"))

The browser's history gets the new address and the client's sub pages take it as their
current route: the page is not drawn again now, and Back draws the previous address's page
(its query parameters changed). ``ui.navigate.to`` would draw the page again at once.
"""

from __future__ import annotations

import json

from nicegui import Client, context
from nicegui.elements.sub_pages import SubPages

__all__ = ["push_address"]


def push_address(url: str, *, replace: bool = False, client: Client | None = None) -> None:
    """Push ``url`` (a client path, as ``app.url`` gives) to the history, as the current
    route of the sub pages, without drawing them again. The same address: nothing.
    ``replace``: in place of the current history entry (a page's first state, when its
    address did not say it: Back then skips it). ``client``: the page's (a handler whose
    element was deleted has no context)."""
    client = client or context.client
    router = client.sub_pages_router
    if router.current_path == url:
        return
    router.current_path = url
    view = getattr(client, "tgzr_shell", None)
    if view is not None and view.app is not None:
        view.shell.moved(view.app, url)  # the app switcher comes back here
    for element in client.layout.descendants():
        if isinstance(element, SubPages):
            match = element._find_matching_path()  # noqa: SLF001 - NiceGUI has no public way to move the route
            if match is not None:
                element._set_match(match)  # noqa: SLF001
    path = json.dumps(url)
    if replace:
        client.run_javascript(f"history.replaceState({{page: {path}}}, '', (window.path_prefix || '') + {path});")
        return
    # The form NiceGUI's own navigation sends (its user simulation recognizes it).
    client.run_javascript(
        f"""
        const fullPath = (window.path_prefix || '') + {path};
        if (window.location.pathname + window.location.search + window.location.hash !== fullPath) {{
            history.pushState({{page: {path}}}, "", fullPath);
        }}
        """
    )

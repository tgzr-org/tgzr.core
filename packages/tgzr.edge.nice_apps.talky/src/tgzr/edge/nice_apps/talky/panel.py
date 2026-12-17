"""The right drawer's tab: the conversation an action opened, kept until another one is opened
(:data:`~.app.panel`), drawn narrow by :func:`~.view.conversation_view`. The tab's badge counts
unread mentions. The panel is drawn again on every page; the composer keeps its text in the draft.
"""

from __future__ import annotations

from typing import Any

from nicegui import ui
from tgzr.edge.nice_apps.talky.app import app, inbox, panel
from tgzr.edge.nice_apps.talky.view import conversation_view


@app.right_panel
def conversation_panel(tab: ui.tab, shown: Any, path: str) -> None:
    with tab:
        ui.badge(color="negative").mark("talky-tab-badge").bind_text_from(
            inbox, "version", backward=lambda _v: str(len(inbox.known_mentions)) if inbox.known_mentions else ""
        ).bind_visibility_from(inbox, "version", backward=lambda _v: bool(inbox.known_mentions))
    conversation_view(panel)

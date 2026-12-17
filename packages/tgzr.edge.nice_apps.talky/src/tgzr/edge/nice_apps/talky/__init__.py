"""Talky: the client app of the org's ``talky`` module (client API 3.6, V3-D76).

* "Talk about this" (:mod:`.actions`), on every entity item: opens the entity's conversation in the
  right drawer (:mod:`.panel`);
* the message menu's actions, in the app's ``talky.message`` context; ``talky.composer`` beside
  the message box, for other packages' actions;
* the pages (:mod:`.pages`): ``/`` the member's conversations, ``/mentions``, ``/c/{entity}``
  the large view;
* drafts on this computer (:mod:`.drafts`); notifications for new mentions (:mod:`.app`).
"""

from tgzr.edge.nice_apps.talky import actions, pages, panel, tile  # noqa: F401 - they register
from tgzr.edge.nice_apps.talky.app import ConversationRef, MessageRef, app
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import AppPlugin

__all__ = ["ConversationRef", "MessageRef", "TalkyPlugin", "app"]


class TalkyPlugin(AppPlugin):
    def get_app(self) -> NiceApp:
        return app

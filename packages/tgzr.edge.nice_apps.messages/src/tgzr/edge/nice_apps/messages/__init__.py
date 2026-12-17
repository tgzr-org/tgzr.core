"""Messages: the client app of the org's ``messages`` module (client API 3, V3-D45).

* ``/apps/messages``: the Inbox (:mod:`.inbox_page`); ``/outbox``: what you sent, with read
  receipts (:mod:`.outbox_page`); ``/preferences``: categories' icons and colors, the mini inbox's
  search (:mod:`.preferences_page`);
* ``widget:messages:unread``: the unread count (all, or one category), live;
* the right drawer's mini inbox (:mod:`.panels`);
* the :class:`~.service.MessageService` other apps use to send, or open the compose dialog.
"""

from tgzr.edge.nice_apps.messages import inbox_page, outbox_page, panels, preferences_page  # noqa: F401 - they register
from tgzr.edge.nice_apps.messages.app import app
from tgzr.edge.nice_apps.messages.service import DefaultMessageService, MessageService
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import AppPlugin
from tgzr.edge.nice_client.services import ServicePriority

__all__ = ["MessageService", "MessagesPlugin", "app"]

app.provide(MessageService, DefaultMessageService, priority=ServicePriority.DEFAULT)


class MessagesPlugin(AppPlugin):
    def get_app(self) -> NiceApp:
        return app

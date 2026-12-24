"""The message service other apps use (D65, V3-D45)::

    from tgzr.edge.nice_apps.messages.service import MessageService

    messages = app.require(MessageService)                     # at module level
    messages.get().send(["member:42"], "Render done", "SH010 rendered")      # blocking: in run.io_bound
    await messages.get().compose(to=["group:layout"], subject="Notes on SH010")  # the dialog, prefilled

``send`` runs the org's ``messages.Message.send`` command as the user (their permissions apply:
a remote UI body needs ``messages:send_ui``). The org's command is also the API for what runs
elsewhere (module reactions, reactors).
"""

from __future__ import annotations

from abc import abstractmethod

from tgzr.edge.nice_client.services import Service
from tgzr.orgs.modules.messages import contract

__all__ = ["DefaultMessageService", "MessageService"]


class MessageService(Service):
    """Send messages to the org's members and groups."""

    @abstractmethod
    def send(
        self,
        to: list[str],
        subject: str,
        body: str = "",
        *,
        body_format: contract.BodyFormat = "text",
        tags: list[str] | None = None,
        entity_id: str | None = None,
        sender_label: str = "",
    ) -> str:
        """Send (blocking); the message's id. ``to``: ``member:<id>`` and ``group:<name>``."""

    @abstractmethod
    async def compose(
        self, to: list[str] | None = None, subject: str = "", body: str = "", *, entity_id: str | None = None
    ) -> str | None:
        """Open the compose dialog, prefilled; the sent message's id, or None."""


class DefaultMessageService(MessageService):
    def send(
        self,
        to: list[str],
        subject: str,
        body: str = "",
        *,
        body_format: contract.BodyFormat = "text",
        tags: list[str] | None = None,
        entity_id: str | None = None,
        sender_label: str = "",
    ) -> str:
        session = self.provider.context.session
        if session is None:
            raise RuntimeError("not signed in to the org")
        payload = contract.SendMessage(
            to=to,
            subject=subject,
            body=body,
            body_format=body_format,
            tags=tags or [],
            entity_id=entity_id,
            sender_label=sender_label,
        )
        return session.c(contract.send, payload).aggregate_id

    async def compose(
        self, to: list[str] | None = None, subject: str = "", body: str = "", *, entity_id: str | None = None
    ) -> str | None:
        from tgzr.edge.nice_apps.messages.compose import compose
        from tgzr.edge.nice_client.mentions import org_resolve

        session = self.provider.context.session
        if session is None:
            raise RuntimeError("not signed in to the org")
        # The chips show names (an entity: its path), not ids.
        prefilled = await org_resolve(session, [*(to or []), *([f"entity:{entity_id}"] if entity_id else [])])
        people = [s for s in prefilled if s.kind != "entity"]
        entity = next((s for s in prefilled if s.kind == "entity"), None)
        return await compose(people, subject, body, entity=entity)

"""The compose dialog: To (members and groups), subject, an entity, tags, and a body with
mentions (V3-D45)."""

from __future__ import annotations

from typing import Any

from nicegui import run, ui
from tgzr.edge.nice_apps.messages.app import refresh_counts, session, state
from tgzr.edge.nice_client.mentions import org_suggest
from tgzr.libs.nice.controls.mentions import MentionInput, MentionPicker, Suggestion
from tgzr.orgs.modules.messages import contract


async def compose(
    to: list[Suggestion] | None = None,
    subject: str = "",
    body: str = "",
    *,
    entity: Suggestion | None = None,
    in_reply_to: str | None = None,
) -> str | None:
    """Open the compose dialog (prefilled); the sent message's id, or None when cancelled."""
    s = session()
    suggest = org_suggest(s)
    with ui.dialog() as dialog, ui.card().classes("w-[44rem] max-w-full gap-2").mark("messages-compose"):
        ui.label("New message" if not in_reply_to else "Reply").classes("text-h6")
        to_field = MentionPicker(suggest, kinds={"member", "group"}, label="To", value=to or []).classes("w-full")
        to_field.mark("messages-compose-to")
        subject_field = ui.input("Subject", value=subject).classes("w-full").mark("messages-compose-subject")
        with ui.row().classes("w-full no-wrap gap-2"):
            entity_field = (
                MentionPicker(
                    suggest,
                    trigger="entities",
                    kinds={"entity"},
                    label="About",
                    value=[entity] if entity else [],
                    multiple=False,
                )
                .classes("grow")
                .mark("messages-compose-entity")
            )
            tags_field = ui.input("Tags", placeholder="comma separated").classes("w-48").mark("messages-compose-tags")
        body_field = MentionInput(suggest, label="Message (markdown; @ people, # entities)", value=body)
        body_field.mark("messages-compose-body")
        error = ui.label("").classes("text-negative text-sm").mark("messages-compose-error")

        async def send() -> None:
            payload = contract.SendMessage(
                to=[p.id for p in to_field.picked],
                subject=(subject_field.value or "").strip(),
                body=body_field.text,
                tags=[t.strip() for t in (tags_field.value or "").split(",") if t.strip()],
                entity_id=entity_field.picked[0].id.removeprefix("entity:") if entity_field.picked else None,
                in_reply_to=in_reply_to,
            )
            try:
                result: Any = await run.io_bound(s.c, contract.send, payload)
            except Exception as e:  # noqa: BLE001 - said in the dialog
                error.set_text(f"Not sent: {e}")
                return
            dialog.submit(getattr(result, "aggregate_id", None))

        def check() -> None:
            send_button.set_enabled(bool(to_field.picked) and bool((subject_field.value or "").strip()))

        to_field.on_value_change(lambda _e: check())
        subject_field.on_value_change(lambda _e: check())
        with ui.row().classes("w-full justify-end"):
            ui.button("Cancel", on_click=lambda: dialog.submit(None)).props("flat")
            send_button = (
                ui.button("Send", icon="send", on_click=send).props("color=primary").mark("messages-compose-send")
            )
        check()
    sent = await dialog
    dialog.delete()
    if sent:
        ui.notify("Sent", type="positive")
        await run.io_bound(refresh_counts)  # replying to yourself, an outbox open elsewhere
        state.changed()
    return sent

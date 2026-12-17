"""Terms of use in the client (V3-D78, client API 3.6): ``app.require_agreement(name)``.

The org refuses a command that needs an agreement the member has not given
(``agreement_required``). Apps ask first: this module reads the member's status,
shows the terms' text when needed, and records the agreement. In a headless client
there is nobody to ask: it raises :class:`AgreementRequired`.
"""

from __future__ import annotations

import asyncio
from typing import Any

from tgzr.orgs.contract.builtins import terms as contract

__all__ = ["AgreementRequired", "require_agreement", "terms_dialog"]


class AgreementRequired(Exception):
    """The member has not agreed to the current version of these terms, and nobody can be asked."""

    def __init__(self, name: str, version: int) -> None:
        super().__init__(f"agree to the terms {name!r} (version {version}) first, in a client with a window")
        self.name = name
        self.version = version


async def require_agreement(context: Any, name: str) -> bool:
    """True when the member agreed (now or earlier), False when they declined."""
    from tgzr.edge.nice_client.runtime import io

    session = context.session
    if session is None:
        raise RuntimeError("no org session: terms need a signed-in client")
    status = await io(session.query, contract.status, {"name": name})
    if status.agreed:
        return True
    if context.runtime.window == "headless":
        raise AgreementRequired(name, status.version)
    row = await io(session.query, contract.get, {"name": name})
    if not await terms_dialog(row):
        return False
    await io(session.command, contract.agree, contract.Agree(name=name, version=row.version))
    return True


async def terms_dialog(row: contract.TermsRow) -> bool:
    """Show the terms; True when the member chose I agree."""
    from nicegui import ui

    answer: asyncio.Future[bool] = asyncio.get_running_loop().create_future()

    def close(value: bool) -> None:
        if not answer.done():
            answer.set_result(value)
        dialog.close()

    with (
        ui.dialog().props("persistent").mark(f"terms-{row.name}") as dialog,
        ui.card().style(
            "width: min(60rem, 92vw); max-width: 92vw"  # Quasar caps dialogs at 560px: terms need room
        ),
    ):
        ui.label(row.title).classes("text-h6")
        ui.label(f"Version {row.version}").classes("text-caption opacity-70")
        with ui.scroll_area().classes("w-full h-[60vh]"):
            ui.markdown(row.text)
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Cancel", on_click=lambda: close(False)).props("flat").mark("terms-cancel")
            ui.button("I agree", on_click=lambda: close(True)).props("color=primary").mark("terms-agree")
    dialog.on("hide", lambda: close(False))
    dialog.open()
    return await answer

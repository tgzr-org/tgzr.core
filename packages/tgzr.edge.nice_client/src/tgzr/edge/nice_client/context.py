"""The current entity context (client API 3, desktop.md "The client").

The shell's context picker browses the org's entity tree (only what the user
can view: the ``entities`` queries are filtered by the org) and sets the
current context. It is kept in the ``manage/context`` user document, so it
follows the user to their other machines, and apps read it as
``app.context.entity`` and follow it with ``@app.on_context_change``.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

__all__ = ["ContextDocument", "ContextState", "EntityRef"]

log = logging.getLogger("tgzr.edge.nice_client.context")


@dataclass(frozen=True)
class EntityRef:
    """An entity of the org: what the user picked as their context."""

    id: str
    type: str
    code: str
    path: str = ""  # readable: "Project X / EP03 / SH010" (codes, root first)
    name: str = ""

    @property
    def label(self) -> str:
        return self.path or self.code

    def to_json(self) -> dict[str, str]:
        return {"id": self.id, "type": self.type, "code": self.code, "path": self.path, "name": self.name}

    @classmethod
    def from_row(cls, row: Any, path: str = "") -> EntityRef:
        """From an ``entities`` ``EntityRow`` (or its dict)."""
        get = (lambda k: row.get(k, "")) if isinstance(row, dict) else (lambda k: getattr(row, k, ""))
        return cls(id=str(get("id")), type=str(get("type")), code=str(get("code")), path=path, name=str(get("name")))


class ContextDocument(BaseModel):
    """The ``manage/context`` user document."""

    entity: dict[str, str] | None = None
    recent: list[dict[str, str]] = []


Listener = Callable[[EntityRef | None], Any]


class ContextState:
    """The current context of one client process (one user, one org).

    ``listeners`` are called with the new entity (or None) after each change;
    the app manager registers one that calls the apps' ``@on_context_change``
    handlers."""

    RECENT = 8

    def __init__(self) -> None:
        self.entity: EntityRef | None = None
        self.recent: list[EntityRef] = []
        self.listeners: list[Listener] = []
        self.revision = 0  # counts changes: pages follow it with timers or bindings
        self._document: Any = None  # a UserDocument[ContextDocument], once bound

    def bind_document(self, document: Any) -> None:
        """Restore from (and save to) the ``manage/context`` user document."""
        self._document = document
        self._restore()
        document.on_change(lambda _value: self._restore(notify=True))

    def _restore(self, notify: bool = False) -> None:
        try:
            value: ContextDocument = self._document.load()
        except Exception as e:  # noqa: BLE001 - a damaged document never stops the client
            log.warning("ignoring the stored context: %s", e)
            return
        entity = _ref(value.entity)
        self.recent = [r for r in (_ref(d) for d in value.recent) if r is not None]
        if entity != self.entity:
            self.entity = entity
            self.revision += 1
            if notify:
                self._notify()

    def set(self, entity: EntityRef | None) -> None:
        """Pick ``entity`` (None: no context)."""
        if entity == self.entity:
            return
        self.entity = entity
        if entity is not None:
            self.recent = [entity, *[r for r in self.recent if r.id != entity.id]][: self.RECENT]
        self.revision += 1
        if self._document is not None:
            self._document.save(
                ContextDocument(entity=entity.to_json() if entity else None, recent=[r.to_json() for r in self.recent])
            )
        self._notify()

    def _notify(self) -> None:
        for listener in list(self.listeners):
            try:
                listener(self.entity)
            except Exception:  # noqa: BLE001 - one listener must not stop the others
                log.exception("context listener %r failed", listener)


def _ref(data: dict[str, str] | None) -> EntityRef | None:
    if not data or not data.get("id"):
        return None
    return EntityRef(
        id=data["id"],
        type=data.get("type", ""),
        code=data.get("code", ""),
        path=data.get("path", ""),
        name=data.get("name", ""),
    )

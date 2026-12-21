"""The module's contract: its settings key, importable without the org (V3-D10).

Clients read it typed::

    from tgzr.orgs.modules.entity_settings_example import contract

    look = session.settings(contract.look, entity_id)  # an EntityLook
    look = app.context.settings(contract.look)  # in a NiceApp: the current entity's
"""

from __future__ import annotations

from pydantic import BaseModel, Field
from tgzr.orgs.contract import SettingsKeyRef

__all__ = ["NAMESPACE", "PERM_EDIT", "EntityLook", "look"]

NAMESPACE = "entity_settings_example"
PERM_EDIT = f"{NAMESPACE}:edit"


class EntityLook(BaseModel):
    """How an entity looks in the example app. Each field is inherited on its own: a shot
    can set its color and keep its project's tags (settings.md, "the fold")."""

    color: str = Field(
        default="#808080",
        pattern=r"^#[0-9a-fA-F]{6}$",
        description="A color, as #rrggbb",
        json_schema_extra={"format": "color"},  # a color picker in the client's forms
    )
    tags: list[str] = Field(
        default_factory=list,
        description="Tags; a list set on a level replaces the inherited one (lists are not merged)",
    )


look = SettingsKeyRef[EntityLook](f"{NAMESPACE}.look")

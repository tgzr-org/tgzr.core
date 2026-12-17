"""The app's preferences (a user document: they follow the user to their other machines)."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, Field
from tgzr.libs.nice.controls.pydantic_ui import UI, ModelField
from tgzr.orgs.modules.messages.contract import MessageFilter


class CategoryStyle(BaseModel):
    icon: str = Field(default="label", description="A Material icon name")
    color: str = Field(default="", description="A color (#rrggbb, or a Quasar color like 'primary')")
    in_header: bool = Field(default=False, description="Its unread count in the header, on every page")


class Preferences(BaseModel):
    categories: dict[str, CategoryStyle] = Field(
        default_factory=dict, description="An icon and a color for each of your categories"
    )
    # In the Preferences form: closed until opened (a whole search form; most users keep the default).
    mini_inbox: Annotated[
        MessageFilter,
        ModelField.Options(collapsed=True),
        UI(label="Mini inbox: the messages it shows", classes="messages-preferences-mini-inbox"),
    ] = Field(
        default_factory=lambda: MessageFilter(unread_only=True),
        description="What the mini inbox (the right drawer) shows",
    )
    mini_inbox_size: int = Field(default=8, ge=1, le=50, description="Messages shown in the mini inbox")
    notify: bool = Field(default=True, description="A desktop notification when a message arrives")
    group_by_category: bool = Field(default=False, description="Group the inbox by category")


def style_of(preferences: Preferences, category: str) -> CategoryStyle:
    return preferences.categories.get(category) or CategoryStyle(icon="inbox" if not category else "label")

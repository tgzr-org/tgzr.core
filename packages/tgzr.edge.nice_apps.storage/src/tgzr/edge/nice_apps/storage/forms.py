"""Forms for a storage type's models: a picker of org secrets for ``SecretRef`` fields, a
password input for ``SecretStr`` fields (a client's own token, kept in the keyring)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from nicegui import ui
from pydantic import SecretStr
from tgzr.libs.nice.controls.pydantic_ui import FieldFactory, FieldSpec, FieldUI
from tgzr.orgs.contract import secret_refs

__all__ = ["form_factory"]


def form_factory(secret_names: Sequence[str] | None = ()) -> FieldFactory:
    """The fields of a type's forms; ``secret_names``: the org's secrets, for the picker,
    ``None`` when the caller may not see them (no ``secrets:read``)."""
    hidden = secret_names is None
    names = sorted(secret_names or ())

    class SecretRefField(FieldUI):
        """The name of an org secret, picked among the org's."""

        @classmethod
        def matches(cls, spec: FieldSpec) -> bool:
            return spec.name in secret_refs(spec.model)

        def build_input(self, value: Any) -> None:
            options = sorted({*names, value} - {None, ""})
            element = ui.select(
                options,
                label=self.spec.label,
                value=value or None,
                clearable=self.spec.nullable,
                on_change=self.changed,
            ).classes("w-full")
            self.apply_ui(element)
            # After apply_ui: why the picker is empty matters more than the field's description.
            if hidden:
                element.props["hint"] = (
                    "You may not see the org's secrets: an org admin or a secrets manager picks this one"
                )
            elif not options:
                element.props["hint"] = "No secret yet: create one in the org's Admin > Secrets"

    class SecretStrField(FieldUI):
        """A secret typed on this computer, never shown again (retype it to save the form)."""

        @classmethod
        def matches(cls, spec: FieldSpec) -> bool:
            return spec.annotation is SecretStr

        def build_input(self, value: Any) -> None:
            element = ui.input(self.spec.label, password=True, password_toggle_button=True, on_change=self.changed)
            self.apply_ui(element.classes("w-full"))

    factory = FieldFactory.default()
    factory.register(SecretRefField)
    factory.register(SecretStrField)
    return factory

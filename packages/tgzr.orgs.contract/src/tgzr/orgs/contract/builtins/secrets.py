"""The ``secrets`` builtin's contract (V3-D62, secrets.md): named values, granted per secret.

An org admin creates a secret (``secrets.Secret.create``), rotates its value
(``set_value``) and deletes it; who may read the value is granted on the secret itself
(``access.grant`` on ``secret:<id>``, relation ``user``)::

    value = session.query(reveal_secret, {"name": "render-storage-s3"}).value

A module's model names a secret with :data:`SecretRef`; module code on the org reads its value
with ``ctx.module.secret(name)``::

    class FtpConfig(BaseModel):
        host: str
        password: SecretRef  # the name of a secret, never its value

    secret_refs(FtpConfig)  # ["password"]

A value is a personal field whose data subject is a new id per value: once rotated or
deleted, it cannot be read anywhere, the log included. Keep revealed values in memory only.
"""

from __future__ import annotations

import typing
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, Field, StringConstraints
from tgzr.orgs.contract.events import DomainEvent
from tgzr.orgs.contract.refs import CommandRef, NoParams, NoPayload, QueryRef

__all__ = [
    "MAX_VALUE_LENGTH",
    "SECRET_NAME_PATTERN",
    "SECRET_REF_FORMAT",
    "CreateSecret",
    "RevealParams",
    "RevealedSecret",
    "SecretCreated",
    "SecretDeleted",
    "SecretRef",
    "SecretRow",
    "SecretValueSet",
    "SetSecretValue",
    "create_secret",
    "delete_secret",
    "list_secrets",
    "reveal_secret",
    "secret_object",
    "secret_refs",
    "set_secret_value",
]

SECRET_NAME_PATTERN = r"^[a-z][a-z0-9_.-]{1,60}$"
SECRET_REF_FORMAT = "tgzr-secret-ref"  # the JSON Schema format of a SecretRef field (pickers)
MAX_VALUE_LENGTH = 65536  # a PEM private key fits


class _SecretRefMark:
    """Marks a string field as a secret's name (``SecretRef``)."""

    def __get_pydantic_json_schema__(self, core_schema: Any, handler: Any) -> Any:
        schema = handler(core_schema)
        schema["format"] = SECRET_REF_FORMAT
        return schema

    def __repr__(self) -> str:
        return "SecretRef"


_MARK = _SecretRefMark()

SecretRef = Annotated[str, StringConstraints(pattern=SECRET_NAME_PATTERN), _MARK]
"""The name of a secret (``secrets.Secret``), as a model field: never its value."""


def _is_ref(annotation: Any) -> bool:
    if typing.get_origin(annotation) is Annotated:
        return any(m is _MARK for m in typing.get_args(annotation)[1:])
    return any(_is_ref(a) for a in typing.get_args(annotation))  # Optional[SecretRef]


def secret_refs(model: type[BaseModel]) -> list[str]:
    """The fields of ``model`` that name a secret (:data:`SecretRef`, also optional)."""
    out: list[str] = []
    for name, info in model.model_fields.items():
        if any(m is _MARK for m in info.metadata) or _is_ref(info.annotation):
            out.append(name)
    return out


def secret_object(secret_id: str) -> str:
    """The access object of a secret: grants of ``user`` on it allow ``secrets:reveal``."""
    return f"secret:{secret_id}"


# -- events (stream ``secrets.Secret``, readable with secrets:admin) ------------------------


class SecretCreated(DomainEvent):
    TOPIC = "secrets.Secret.Created"
    PERSONAL_FIELDS = ("value",)
    DATA_SUBJECT = "value_id"  # one key per value: a rotated value is erased with it
    name: str
    description: str = ""
    value_id: str
    value: Any  # a string; an encrypted marker until read, None once erased


class SecretValueSet(DomainEvent):
    TOPIC = "secrets.Secret.ValueSet"
    PERSONAL_FIELDS = ("value",)
    DATA_SUBJECT = "value_id"
    value_id: str
    replaces: str  # the previous value's id: its key is erased
    value: Any


class SecretDeleted(DomainEvent):
    TOPIC = "secrets.Secret.Deleted"
    name: str
    value_id: str  # the last value's id: its key is erased


# -- commands and queries -------------------------------------------------------------------


class CreateSecret(BaseModel):
    name: str = Field(pattern=SECRET_NAME_PATTERN, description="Unique among the org's secrets")
    description: str = Field(default="", max_length=500, description="What it is for (no secret here)")
    value: str = Field(min_length=1, max_length=MAX_VALUE_LENGTH, description="The secret value")


class SetSecretValue(BaseModel):
    value: str = Field(min_length=1, max_length=MAX_VALUE_LENGTH)


class SecretRow(BaseModel):
    """A secret without its value."""

    id: str
    name: str
    description: str = ""
    changed_by: str | None = None
    changed_at: datetime | None = None


class RevealParams(BaseModel):
    name: str


class RevealedSecret(BaseModel):
    name: str
    value: str


create_secret = CommandRef[CreateSecret]("secrets.Secret.create", creates=True)
set_secret_value = CommandRef[SetSecretValue]("secrets.Secret.set_value")
delete_secret = CommandRef[NoPayload]("secrets.Secret.delete")
list_secrets = QueryRef[NoParams, list[SecretRow]]("secrets.list")
reveal_secret = QueryRef[RevealParams, RevealedSecret]("secrets.reveal")

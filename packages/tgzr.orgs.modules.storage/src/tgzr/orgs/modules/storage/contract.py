"""The storage module's contract (V3-D63, storage.md): importable without the org (V3-D10).

A storage is a named place of the studio (a NAS, an S3 bucket, an FTP server...) that apps
move files to and from. An org admin defines it with a **type** and the type's
configuration; a type comes from a module (its configuration and how its credentials are
issued) and a client package (its operations, ``tgzr.libs.storage``)::

    class FtpConfig(BaseModel):
        host: str
        password: SecretRef  # the name of an org secret, never its value

    FTP = StorageType(name="ftp", title="FTP", config=FtpConfig)

Clients read the definitions and ask the org for credentials::

    rows = session.query(contract.storages)                       # list[StorageRow]
    creds = session.query(contract.credentials, {"name": "renders"})  # Credentials

Reactors follow ``storage.Storage.Created``, ``Updated`` and ``Deleted`` (``storage:read``).
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from tgzr.orgs.contract import CommandRef, DomainEvent, NoParams, NoPayload, OrgRelationRef, QueryRef

__all__ = [
    "MANAGER",
    "NAME_PATTERN",
    "NAMESPACE",
    "NAS",
    "OBJECT_TYPE",
    "TYPE_NAME_PATTERN",
    "CreateStorage",
    "Credentials",
    "CredentialsParams",
    "MemberNamesParams",
    "NasConfig",
    "NoClientConfig",
    "PLATFORMS",
    "Platform",
    "StorageCreated",
    "StorageDeleted",
    "StorageItemRef",
    "StorageRow",
    "StorageType",
    "StorageUpdated",
    "TypeRow",
    "UpdateStorage",
    "create_storage",
    "credentials",
    "current_platform",
    "delete_storage",
    "member_names",
    "storage_object",
    "storages",
    "types",
    "update_storage",
]

NAMESPACE = "storage"

# The org relation storage managers hold (V3-D84, module API 3.0; proposal under review):
# org:self#storage:manager@group:td#member grants storage:admin without being an org admin.
MANAGER = OrgRelationRef(
    NAMESPACE,
    "manager",
    title="Storage managers",
    description="Create, configure and delete storages, and grant their use.",
)
NAME_PATTERN = r"^[a-z][a-z0-9_-]{1,40}$"
TYPE_NAME_PATTERN = r"^[a-z][a-z0-9_]{1,40}$"
OBJECT_TYPE = "storage:storage"  # the module's access object type (relation "user")


def storage_object(storage_id: str) -> str:
    """The access object of a storage: grants of ``user`` on it allow ``storage:use``."""
    return f"{OBJECT_TYPE}:{storage_id}"


# -- types ----------------------------------------------------------------------------------


class NoClientConfig(BaseModel):
    """A type with nothing to configure per computer besides the local folder."""

    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True)
class StorageType:
    """A storage type, shared by the org (its module) and clients (its backend).

    - ``config``: the org's configuration, readable by every member; secrets are
      :data:`tgzr.orgs.contract.SecretRef` fields (the name of an org secret).
    - ``client``: what each computer configures besides the local folder; a ``SecretStr``
      field (a user's own token) is kept in the keyring.
    """

    name: str
    title: str
    config: type[BaseModel]
    client: type[BaseModel] = field(default=NoClientConfig)
    description: str = ""

    def __post_init__(self) -> None:
        if not re.match(TYPE_NAME_PATTERN, self.name):
            raise ValueError(f"storage type {self.name!r}: write a name like 's3' ({TYPE_NAME_PATTERN})")
        for what in ("config", "client"):
            model = getattr(self, what)
            if not (isinstance(model, type) and issubclass(model, BaseModel)):
                raise TypeError(f"storage type {self.name}: {what} must be a pydantic model class")


class Credentials(BaseModel):
    """What a client needs to reach a storage, issued by the org for one caller: short-lived
    (``expires_at``) when the type brokers them, the secret itself otherwise, nothing for a
    type the OS controls. Keep it in memory only."""

    values: dict[str, str] = Field(default_factory=dict)
    expires_at: datetime | None = None
    # The member they are issued to (an opaque id, None for a service): what a push records as
    # its pusher. Names come from ``member_names``, so no name is ever written to a storage.
    member_id: str | None = None

    def expires_within(self, seconds: float) -> bool:
        if self.expires_at is None:
            return False
        return self.expires_at - datetime.now(timezone.utc) < timedelta(seconds=seconds)


Platform = Literal["linux", "windows", "darwin"]
PLATFORMS: tuple[Platform, ...] = ("linux", "windows", "darwin")


def current_platform() -> Platform:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "darwin"
    return "linux"


class NasConfig(BaseModel):
    """A folder every computer mounts (SMB, NFS): its path on each platform (one at least)."""

    model_config = ConfigDict(extra="forbid")

    linux: str | None = Field(default=None, description="The mounted folder on Linux, e.g. /mnt/projects")
    windows: str | None = Field(default=None, description=r"The folder on Windows, e.g. \\nas\projects or P:\projects")
    darwin: str | None = Field(default=None, description="The mounted folder on macOS, e.g. /Volumes/projects")

    @model_validator(mode="after")
    def _one_platform(self) -> NasConfig:
        if not self.roots:
            raise ValueError("give the folder for one platform at least (linux, windows or darwin)")
        return self

    @property
    def roots(self) -> dict[Platform, str]:
        """The folder of each platform that has one."""
        return {p: v for p in PLATFORMS if (v := getattr(self, p))}


NAS = StorageType(
    name="nas",
    title="NAS",
    config=NasConfig,
    description="A shared folder every computer mounts; the computer's access decides who reads it",
)


# -- events (stream ``storage.Storage``, readable with storage:read) -------------------------


class StorageCreated(DomainEvent):
    TOPIC = "storage.Storage.Created"
    name: str
    type: str
    config: dict[str, Any]  # the type's model in its JSON form (names secrets, never holds one)
    description: str = ""


class StorageUpdated(DomainEvent):
    TOPIC = "storage.Storage.Updated"
    name: str
    type: str
    config: dict[str, Any]  # the whole configuration (replaces the previous one)
    description: str = ""


class StorageDeleted(DomainEvent):
    TOPIC = "storage.Storage.Deleted"
    name: str
    type: str


# -- commands and queries -------------------------------------------------------------------


class CreateStorage(BaseModel):
    name: str = Field(pattern=NAME_PATTERN, description="Unique; other modules' settings name it")
    type: str = Field(pattern=TYPE_NAME_PATTERN, description="An installed storage type")
    config: dict[str, Any] = Field(default_factory=dict, description="The type's configuration")
    description: str = Field(default="", max_length=500)


class UpdateStorage(BaseModel):
    config: dict[str, Any] = Field(description="The whole configuration")
    description: str = Field(default="", max_length=500)


class StorageRow(BaseModel):
    id: str
    name: str
    type: str
    config: dict[str, Any]
    description: str = ""


@dataclass(frozen=True)
class StorageItemRef:
    """A file or folder of a storage, as the Storage app's browser shows it: the item of its
    ``storage.item_menu`` action context (V3-D58), where the app's own commands and other apps'
    actions show. ``path`` is the storage path (POSIX, relative to the storage's root), which
    naming reads (V3-D64); ``local`` the path on this computer when the item is there;
    ``in_storage`` whether it is in the storage."""

    storage: str
    path: str
    is_dir: bool
    local: str | None = None
    in_storage: bool = False


class TypeRow(BaseModel):
    name: str
    title: str
    description: str = ""
    config_schema: dict[str, Any]
    client_schema: dict[str, Any]


class CredentialsParams(BaseModel):
    name: str


class MemberNamesParams(BaseModel):
    ids: list[str] = Field(max_length=500)


create_storage = CommandRef[CreateStorage]("storage.Storage.create", creates=True)
update_storage = CommandRef[UpdateStorage]("storage.Storage.update")
delete_storage = CommandRef[NoPayload]("storage.Storage.delete")
storages = QueryRef[NoParams, list[StorageRow]]("storage.storages")
types = QueryRef[NoParams, list[TypeRow]]("storage.types")
credentials = QueryRef[CredentialsParams, Credentials]("storage.credentials")
member_names = QueryRef[MemberNamesParams, dict[str, str]]("storage.member_names")

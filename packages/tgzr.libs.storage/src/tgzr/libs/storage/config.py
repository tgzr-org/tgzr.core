"""A person's storages on this computer (V3-D63, V3-D94): ``storage/config.json`` in their apps
folder of the home (``orgs/<org>/people/<person>/apps``).

Per storage: the **local folder** (where pulled files go and pushed files come from) and the
type's ``client`` model. A ``SecretStr`` field of that model (a user's own token) is kept in
the OS keyring (service ``tgzr.storage``, key ``<org url> <storage name> <this folder>``: the
folder is the person's, in one home), never in the file. Never org data nor user documents: a path only exists on this computer.
"""

from __future__ import annotations

import importlib
import json
import os
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, Field, SecretStr, ValidationError

from .plugin import NotConfigured

__all__ = [
    "KEYRING_SERVICE",
    "ConfigFile",
    "KeyringSecrets",
    "MemorySecrets",
    "SecretStore",
    "StorageConfig",
    "StoragesConfig",
    "secret_fields",
]

KEYRING_SERVICE = "tgzr.storage"


class StorageConfig(BaseModel):
    local_root: str | None = None
    client: dict[str, Any] = Field(default_factory=dict)  # the type's client model, without SecretStr fields


class StoragesConfig(BaseModel):
    storages: dict[str, StorageConfig] = Field(default_factory=dict)

    def of(self, name: str) -> StorageConfig:
        return self.storages.get(name) or StorageConfig()


def secret_fields(model: type[BaseModel]) -> list[str]:
    """The ``SecretStr`` fields of a client model (kept in the keyring)."""
    out: list[str] = []
    for name, info in model.model_fields.items():
        ann = info.annotation
        if ann is SecretStr or SecretStr in getattr(ann, "__args__", ()):
            out.append(name)
    return out


class SecretStore(Protocol):
    def load(self, key: str) -> dict[str, str]: ...
    def save(self, key: str, values: dict[str, str]) -> None: ...


class KeyringSecrets:
    """The OS credential store (``keyring``)."""

    def __init__(self) -> None:
        self._kr: Any = None

    def _keyring(self) -> Any:
        if self._kr is None:
            try:
                self._kr = importlib.import_module("keyring")
            except ImportError:
                raise NotConfigured("storing a storage's client secrets needs the keyring package") from None
        return self._kr

    def load(self, key: str) -> dict[str, str]:
        raw = self._keyring().get_password(KEYRING_SERVICE, key)
        return dict(json.loads(raw)) if raw else {}

    def save(self, key: str, values: dict[str, str]) -> None:
        kr = self._keyring()
        if values:
            kr.set_password(KEYRING_SERVICE, key, json.dumps(values))
            return
        try:
            kr.delete_password(KEYRING_SERVICE, key)
        except kr.errors.PasswordDeleteError:
            pass


class MemorySecrets:
    """For tests and short-lived tools."""

    def __init__(self) -> None:
        self.data: dict[str, dict[str, str]] = {}

    def load(self, key: str) -> dict[str, str]:
        return dict(self.data.get(key, {}))

    def save(self, key: str, values: dict[str, str]) -> None:
        if values:
            self.data[key] = dict(values)
        else:
            self.data.pop(key, None)


class ConfigFile:
    """The configuration file, read at each use (another process may have changed it), with
    the client secrets in a :class:`SecretStore`."""

    def __init__(self, path: Path, org_url: str, secrets: SecretStore | None = None) -> None:
        self.path = path
        self.org_url = org_url.rstrip("/")
        self.secrets: SecretStore = secrets if secrets is not None else KeyringSecrets()

    def load(self) -> StoragesConfig:
        try:
            return StoragesConfig.model_validate_json(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return StoragesConfig()
        except ValueError as e:
            raise NotConfigured(f"{self.path} is not a valid storage configuration: {e}") from e

    def save(self, config: StoragesConfig) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(config.model_dump(mode="json"), indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def _key(self, name: str) -> str:
        return f"{self.org_url} {name} {self.path.parent.resolve()}"

    def set_local_root(self, name: str, folder: str | None) -> None:
        """Set (or, with None, forget) the local folder of storage ``name``."""
        config = self.load()
        entry = config.of(name).model_copy(deep=True)
        entry.local_root = folder or None
        config.storages[name] = entry
        self.save(config)

    def client(self, name: str, model: type[BaseModel]) -> BaseModel:
        """Storage ``name``'s client model on this computer; :class:`NotConfigured` when a
        required field is missing."""
        values: dict[str, Any] = dict(self.load().of(name).client)
        if secret_fields(model):
            values.update(self.secrets.load(self._key(name)))
        try:
            return model.model_validate(values)
        except ValidationError as e:
            missing = ", ".join(str(err["loc"][0]) for err in e.errors() if err["loc"])
            raise NotConfigured(f"set {missing} of storage {name!r} on this computer (Storage > {name})") from None

    def set_client(self, name: str, model: type[BaseModel], values: dict[str, Any]) -> None:
        """Validate ``values`` with the client model and store them: secrets in the keyring."""
        built = model.model_validate(values)
        secret = secret_fields(model)
        plain = built.model_dump(mode="json", exclude=set(secret))
        hidden = {f: getattr(built, f).get_secret_value() for f in secret if getattr(built, f, None) is not None}
        config = self.load()
        entry = config.of(name).model_copy(deep=True)
        entry.client = plain
        config.storages[name] = entry
        self.save(config)
        if secret:
            self.secrets.save(self._key(name), hidden)

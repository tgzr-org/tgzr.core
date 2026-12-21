"""Org configuration (spec: Stack, pydantic-settings).

Sources, highest priority first: explicit arguments, environment variables
(prefix ``TGZR_ORG_``), a ``.env`` file in the working directory, and secret
files in ``secrets_dir`` (one file per field, e.g. ``secrets/master_key``).
Secrets are never stored in the database or logged.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from tgzr.orgs.org.db import StoreConfig

# Scopes clients request at sign-in, published in /info (D52: fixed, not a
# setting). "offline_access" gives desktop clients a refresh token; "email" and
# "profile" release the email, email_verified and name claims a first sign-in
# needs, from the access token or else UserInfo.
OIDC_SCOPES = ("openid", "offline_access", "email", "profile")
PLATFORM_ISSUER = "https://id.collab-platform.example"  # placeholder until the platform OIDC URL is fixed
PLATFORM_INDEX = "https://pi.alpha.tgzr.net/tgzr/beta"  # the platform's package index (the Docker image's default)


class OrgSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TGZR_ORG_",
        env_file=".env",
        env_nested_delimiter="__",
        extra="ignore",
    )

    # -- identity of this org ------------------------------------------
    name: str = "organization"

    # -- database (D5) ---------------------------------------------------
    db_backend: Literal["sqlite", "postgres"] = "sqlite"
    sqlite_path: str = "data/org.sqlite"
    pg_host: str = "127.0.0.1"
    pg_port: int = 5432
    pg_user: str = "tgzr"
    pg_password: SecretStr = SecretStr("")
    pg_dbname: str = "tgzr"
    pg_schema: str = "public"
    pg_pool_size: int = 10

    # -- OIDC (D11) -------------------------------------------------------
    oidc_issuer: str = PLATFORM_ISSUER
    oidc_audience: str = "tgzr.orgs.org"
    oidc_jwks_url: str | None = None  # default: discovered from the issuer
    oidc_client_id: str = "tgzr.edge.home"  # the desktop client's public client id (PKCE)
    oidc_leeway_seconds: int = 30
    # UserInfo completes the email claims when the access token lacks them.
    oidc_userinfo_url: str | None = None  # default: discovered from the issuer
    userinfo_cache_seconds: int = 300
    # D52: an active member's name and verified email are re-read from the
    # provider at most this often (per member and process); 0 turns it off.
    member_profile_refresh_seconds: int = Field(default=3600, ge=0)
    # Bootstrap (D52): invited as 'admin' when the org has no members yet.
    admin_email: str | None = None
    # Seed (D46): org role -> permissions ("*" and "<namespace>:*" wildcards
    # allowed), in effect until a role is created through the built-in 'org'
    # module (admin UI Roles page); from then on the org's stored roles apply.
    # 'admin' is built in (always "*") and needs no entry.
    role_permissions: dict[str, list[str]] = Field(default_factory=lambda: {"member": []})

    # -- modules (D9, D10) -----------------------------------------------
    # publisher name -> the package index (or indexes) that publisher's modules must come from.
    # A list when an index inherits another one (devpi): {"platform": ["<tgzr/beta>", "<studio/beta>"]};
    # the first is the publisher's main index (where `modules install` pins its modules).
    trusted_publishers: dict[str, str | list[str]] = Field(default_factory=lambda: {"platform": PLATFORM_INDEX})
    # Allow modules installed from local paths / editable checkouts (development only).
    allow_local_modules: bool = False
    # Org project directory holding pyproject.toml + uv.lock (the org's environment).
    project_dir: Path = Path(".")
    # Per-module configuration, keyed by namespace.
    module_config: dict[str, dict] = Field(default_factory=dict)

    # -- environments (V3-D19) -------------------------------------------------
    # Targets the org resolves locks for ahead of time (with the targets agents
    # asked for in the last env_recent_target_days), as {python_version, python_platform}.
    env_targets: list[dict[str, str]] = Field(
        default_factory=lambda: [
            {"python_version": "3.12", "python_platform": "x86_64-pc-windows-msvc"},
            {"python_version": "3.12", "python_platform": "x86_64-unknown-linux-gnu"},
        ]
    )
    env_recent_target_days: int = Field(default=30, ge=0)
    # The longest an on-demand resolution may take (uv pip compile).
    env_resolve_timeout: float = Field(default=120.0, gt=0)
    # A failed resolution is tried again after this long (a network error is not final).
    env_failed_retry_seconds: float = Field(default=300.0, ge=0)

    # -- data protection --------------------------------------------------
    # 32 random bytes, base64. Wraps the per-person keys. Required once any
    # module declares personal fields.
    master_key: SecretStr | None = None

    # -- backups ----------------------------------------------------------
    # pg_dump/pg_restore must not be older than the server: point these at
    # matching binaries (or a wrapper) if the host's are older.
    pg_dump_command: list[str] = Field(default_factory=lambda: ["pg_dump"])
    pg_restore_command: list[str] = Field(default_factory=lambda: ["pg_restore"])

    # -- files (open question: optional blob store) ----------------------
    blob_store: Literal["none", "local", "s3"] = "none"
    blob_dir: str = "data/blobs"  # s3: only its tmp/ (uploads in progress)
    max_blob_bytes: int = 100 * 1024 * 1024
    # s3 (V3-D47, the tgzr.orgs.org[s3] extra): any S3-compatible service
    blob_s3_bucket: str = ""
    blob_s3_endpoint_url: str = ""  # "": AWS
    blob_s3_region: str = ""  # "": the service's default
    blob_s3_key_prefix: str = ""
    blob_s3_access_key_id: str = ""
    blob_s3_secret_access_key: SecretStr | None = None  # secrets/blob_s3_secret_access_key

    # -- user documents (D62) ----------------------------------------------
    user_document_max_bytes: int = Field(default=64 * 1024, ge=1)  # one document's JSON

    # -- HTTP --------------------------------------------------------------
    host: str = "127.0.0.1"
    port: int = 8080
    # At a stop (Ctrl+C, SIGTERM), seconds to wait for open connections before closing them.
    # Event streams and the admin UI's websocket never end by themselves; their clients
    # reconnect (and resume) on their own. Below the supervisor's stop_timeout (30 s).
    shutdown_timeout: float = 5.0
    cors_origins: list[str] = Field(default_factory=list)  # empty = CORS off
    max_request_bytes: int = 1_048_576
    rate_limit_per_minute: int = 600  # per client; 0 disables
    read_your_writes_timeout: float = 2.0
    # The IdP adapter creating service clients (V3-D33): 'manual' or an installed
    # tgzr.orgs.idp_adapters entry point.
    idp_adapter: str = "manual"
    # The entity types a new org starts with (V3-D36): 'minimal' (project, task) or 'empty'.
    entity_template: str = "minimal"
    # /health is degraded when a follower lags more than this for a minute.
    health_lag_max: int = 1000
    # Idempotency keys are kept this long (V3-D7).
    idempotency_retention_days: int = 7
    # External base URL (e.g. https://org.acme.example) when behind a reverse
    # proxy; used for the admin UI's OIDC redirect. Default: from the request.
    public_url: str | None = None
    # Org identity (identity.md "Org identity (for links)", cross-org.md): this org's own
    # confidential client at the issuer (client credentials), used to call linked orgs.
    org_client_id: str | None = None
    org_client_subject: str | None = None  # the tokens' 'sub' (default: org_client_id)
    org_client_secret: SecretStr | None = None  # secrets/org_client_secret
    # Farm job tokens (V3-D33): the Ed25519 signing key (PEM, secrets/job_signing_key;
    # generated there when unset) and how long a token lives.
    job_signing_key: SecretStr | None = None
    job_token_hours: float = 72.0
    # Service tokens (V3-D55): the Ed25519 key (secrets/service_signing_key; generated there
    # when unset), separate from the job tokens' key, and how long a token lives.
    service_signing_key: SecretStr | None = None
    service_token_minutes: float = 15.0

    # -- admin UI (D38; extra 'tgzr.orgs.org[admin-ui]') -------------------------
    admin_ui: bool = False  # mount the NiceGUI admin UI at /adminui
    admin_oidc_client_id: str | None = None  # default: oidc_client_id
    admin_ui_storage_secret: SecretStr | None = None  # secrets/admin_ui_storage_secret
    admin_ui_storage_dir: str = "data/admin-ui"  # server-side sessions (tokens)

    def publisher_indexes(self, publisher: str) -> list[str]:
        """The indexes ``publisher``'s modules may come from, its main one first (empty: not trusted)."""
        value = self.trusted_publishers.get(publisher)
        if value is None:
            return []
        return [value] if isinstance(value, str) else list(value)

    def trusted_indexes(self) -> list[str]:
        """Every trusted publisher's indexes, each once, in order."""
        return list(dict.fromkeys(url for pub in self.trusted_publishers for url in self.publisher_indexes(pub)))

    def store_config(self) -> StoreConfig:
        return StoreConfig(
            backend=self.db_backend,
            sqlite_path=self.sqlite_path,
            pg_host=self.pg_host,
            pg_port=self.pg_port,
            pg_user=self.pg_user,
            pg_password=self.pg_password.get_secret_value(),
            pg_dbname=self.pg_dbname,
            pg_schema=self.pg_schema,
            pg_pool_size=self.pg_pool_size,
        )


def load_settings(secrets_dir: str | Path | None = "secrets", **overrides) -> OrgSettings:
    """Settings for the org in the current directory.

    Secret files are named after the setting (``secrets/master_key``,
    ``secrets/pg_password``). An environment variable (``TGZR_ORG_MASTER_KEY``)
    overrides the file; explicit ``overrides`` win over both."""
    sd = Path(secrets_dir) if secrets_dir else None
    if sd is not None and sd.is_dir():
        for f in sorted(sd.iterdir()):
            if f.is_file() and f.name in OrgSettings.model_fields and f"TGZR_ORG_{f.name.upper()}" not in os.environ:
                overrides.setdefault(f.name, f.read_text().strip())
    return OrgSettings(**overrides)


# Replaced by org membership (D52); still set in old orgs' .env files.
_GROUPS = "org membership replaced group mapping (D52)"
# Variable -> why the org ignores it (warned about at start).
OBSOLETE_SETTINGS = {
    "TGZR_ORG_ROLE_MAPPING": _GROUPS,
    "TGZR_ORG_ROLE_CLAIM": _GROUPS,
    "TGZR_ORG_ROLE_CLAIM_SOURCE": _GROUPS,
    "TGZR_ORG_OIDC_SCOPES": "the org always requests " + " ".join(OIDC_SCOPES) + " (D52)",
}


def obsolete_settings(env_file: str | Path | None = ".env") -> list[str]:
    """Obsolete variables set in the environment or in ``env_file``."""
    found = {n for n in OBSOLETE_SETTINGS if n in os.environ}
    if env_file is not None and Path(env_file).is_file():
        for line in Path(env_file).read_text().splitlines():
            name = line.split("=", 1)[0].strip().removeprefix("export ").strip()
            if name.upper() in OBSOLETE_SETTINGS:
                found.add(name.upper())
    return sorted(found)

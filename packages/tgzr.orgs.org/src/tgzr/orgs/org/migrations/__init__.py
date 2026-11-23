"""Programmatic Alembic for the org core and modules.

Each migration set (``core`` or a module namespace) has its own revision
directory and its own version table ``alembic_version_<set>``, so modules
version their projection tables independently of each other and of the org.
The event store's tables (``tgzr.orgs.eventstore``) are part of the core set
(``core_versions/0001_core.py``).
"""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine

HERE = Path(__file__).parent
TEMPLATE_DIR = HERE / "template"
CORE_VERSIONS = HERE / "core_versions"


def version_table(set_name: str) -> str:
    return f"alembic_version_{set_name}"


def _config(versions_dir: Path, set_name: str) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(TEMPLATE_DIR))
    cfg.set_main_option("version_locations", str(versions_dir))
    cfg.set_main_option("path_separator", "os")
    cfg.attributes["version_table"] = version_table(set_name)
    return cfg


def upgrade(engine: Engine, set_name: str, versions_dir: Path, target: str = "heads") -> None:
    cfg = _config(versions_dir, set_name)
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, target)


def downgrade_to_base(engine: Engine, set_name: str, versions_dir: Path) -> None:
    cfg = _config(versions_dir, set_name)
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "base")


def is_current(engine: Engine, set_name: str, versions_dir: Path) -> bool:
    heads = set(ScriptDirectory.from_config(_config(versions_dir, set_name)).get_heads())
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"version_table": version_table(set_name)})
        current = set(ctx.get_current_heads())
    return current == heads


def new_revision(versions_dir: Path, set_name: str, message: str) -> None:
    """Authoring helper: create an empty revision file for a module."""
    versions_dir.mkdir(parents=True, exist_ok=True)
    cfg = _config(versions_dir, set_name)
    command.revision(cfg, message=message, version_path=str(versions_dir))

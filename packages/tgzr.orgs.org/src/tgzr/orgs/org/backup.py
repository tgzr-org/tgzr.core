"""Database backups (spec: CLI ``backup``; open question: SQLite online backup).

* SQLite: the online backup API (consistent copy while the org runs).
* PostgreSQL: ``pg_dump --format=custom`` of the org's schema (restore with
  ``pg_restore``). ``pg_dump`` must be installed and not older than the server.

Backups contain the wrapped per-person keys: an erased person's data remains
recoverable from backups taken before the erasure until those backups expire
(see docs/deployment.md, retention).
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from tgzr.orgs.org.settings import OrgSettings


class BackupError(Exception):
    pass


def default_backup_path(settings: OrgSettings) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    ext = "sqlite" if settings.db_backend == "sqlite" else "pgdump"
    return Path(settings.project_dir) / "backups" / f"org-{stamp}.{ext}"


def backup(settings: OrgSettings, output: Path | None = None) -> Path:
    out = Path(output) if output else default_backup_path(settings)
    out.parent.mkdir(parents=True, exist_ok=True)
    if settings.db_backend == "sqlite":
        src = sqlite3.connect(settings.sqlite_path)
        dst = sqlite3.connect(out)
        try:
            with dst:
                src.backup(dst)
        finally:
            dst.close()
            src.close()
        os.chmod(out, 0o600)
        return out

    tool = list(settings.pg_dump_command)
    if not shutil.which(tool[0]):
        raise BackupError(f"{tool[0]} not found on PATH")
    env = dict(os.environ, PGPASSWORD=settings.pg_password.get_secret_value())
    cmd = [
        *tool,
        "--format=custom",
        f"--host={settings.pg_host}",
        f"--port={settings.pg_port}",
        f"--username={settings.pg_user}",
        f"--schema={settings.pg_schema}",
        f"--file={out}",
        settings.pg_dbname,
    ]
    res = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if res.returncode != 0:
        out.unlink(missing_ok=True)
        raise BackupError(res.stderr.strip())
    os.chmod(out, 0o600)
    return out


def restore_sqlite(backup_file: Path, sqlite_path: str) -> None:
    """Restore a SQLite backup (org must be stopped)."""
    src = sqlite3.connect(backup_file)
    dst = sqlite3.connect(sqlite_path)
    try:
        with dst:
            src.backup(dst)
    finally:
        dst.close()
        src.close()


def restore_postgres(settings: OrgSettings, backup_file: Path) -> None:
    """Restore a ``backup`` dump: drops and recreates the org's schema
    (org must be stopped)."""
    import psycopg

    tool = list(settings.pg_restore_command)
    with psycopg.connect(
        host=settings.pg_host,
        port=settings.pg_port,
        user=settings.pg_user,
        password=settings.pg_password.get_secret_value(),
        dbname=settings.pg_dbname,
        autocommit=True,
    ) as conn:
        conn.execute(f'DROP SCHEMA IF EXISTS "{settings.pg_schema}" CASCADE')
    env = dict(os.environ, PGPASSWORD=settings.pg_password.get_secret_value())
    cmd = [
        *tool,
        f"--host={settings.pg_host}",
        f"--port={settings.pg_port}",
        f"--username={settings.pg_user}",
        f"--dbname={settings.pg_dbname}",
        "--exit-on-error",
        str(backup_file),
    ]
    res = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if res.returncode != 0:
        raise BackupError(res.stderr.strip())

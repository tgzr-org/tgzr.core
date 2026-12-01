"""Reactor hosts and supervised reactors' tokens (V3-D55).

| Route | Auth | What |
|---|---|---|
| ``POST /hosts/enroll {name}`` | a member with ``org:hosts:enroll`` (admin or ``org:self#reactor_host``) | enroll the calling machine: answers ``{host_id, name, secret}``, the secret **once** |
| ``GET /hosts/me/reactors`` | the host's credential (HTTP Basic ``host_id:secret``) | the reactors declared ``placement: lan`` it runs |
| ``POST /reactors/{name}/token`` | the host's credential | a service token for that reactor's service (``reactor``, ``host`` claims; refused once either is removed) |
| ``POST /hosts/me/dccs {dccs: [...]}`` | the host's credential | the host's DCC installs (V3-D57): the org resolves farm ``dcc:*`` environments with them |
| ``POST /hosts/me/launchers {python_version, python_platform}`` | the host's credential | the org root's ``launchers`` lock for the host (V3-D60): its agent probes the DCCs with it |
"""

from __future__ import annotations

import base64
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from tgzr.orgs.contract.builtins.environments import ContextParams, TargetModel
from tgzr.orgs.contract.builtins.hosts import HOST_NAME_PATTERN, ReportDccs


class EnrollRequest(BaseModel):
    name: str = Field(pattern=HOST_NAME_PATTERN)


def _basic(request: Request) -> tuple[str, str]:
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("basic "):
        return "", ""
    try:
        user, _, pwd = base64.b64decode(header[6:]).decode().partition(":")
    except (ValueError, UnicodeDecodeError):
        return "", ""
    return user, pwd


def _refuse(detail: str, status: int = 401) -> JSONResponse:
    return JSONResponse(
        {"error": "invalid_client" if status == 401 else "refused", "error_description": detail}, status
    )


def lan_reactors(org: Any) -> list[Any]:
    from tgzr.orgs.org.builtin.hosts import fresh
    from tgzr.orgs.org.builtin.reactors import REACTORS_PROJECTION, org_reactors

    fresh(org, REACTORS_PROJECTION)
    with org.read_engine.connect() as conn:
        return list(
            conn.execute(
                select(org_reactors).where(org_reactors.c.state == "declared", org_reactors.c.placement == "lan")
            )
        )


def add_hosts_routes(app: FastAPI, org: Any, auth: Any) -> None:
    from tgzr.orgs.org.builtin.hosts import enrolled_host
    from tgzr.orgs.org.service_tokens import hash_secret, new_secret

    @app.post("/hosts/enroll", tags=["org"], operation_id="enroll_host")
    def enroll_host(body: EnrollRequest, p: Any = auth) -> dict[str, str]:
        """Enroll this machine as a reactor host (V3-D55); the secret is shown once."""
        from tgzr.orgs.org.builtin.hosts import HOSTS_PROJECTION, fresh

        fresh(org, HOSTS_PROJECTION)
        secret = new_secret()
        res = org.commands.execute(p, "org.Host", "enroll", {"name": body.name, "secret_hash": hash_secret(secret)})
        return {"host_id": res.aggregate_id, "name": body.name, "secret": secret}

    @app.get("/hosts/me/reactors", tags=["org"], operation_id="host_reactors")
    def host_reactors(request: Request) -> Any:
        host = enrolled_host(org, *_basic(request))
        if host is None:
            return _refuse("unknown or removed host")
        return [
            {"name": r.name, "package": r.package, "version": r.version, "script": r.script} for r in lan_reactors(org)
        ]

    @app.post("/hosts/me/dccs", tags=["org"], operation_id="report_host_dccs")
    def report_host_dccs(body: ReportDccs, request: Request) -> Any:
        """This host's DCC installs, as its agent probed them (V3-D57)."""
        from tgzr.orgs.org.auth import system_principal
        from tgzr.orgs.org.builtin.hosts import PERM_HOSTS_REPORT

        host = enrolled_host(org, *_basic(request))
        if host is None:
            return _refuse("unknown or removed host")
        who = system_principal(f"host:{host.name}", (PERM_HOSTS_REPORT,))
        res = org.commands.execute(who, "org.Host", "report_dccs", body.model_dump(), host.id)
        return {"host": host.name, "dccs": len(body.dccs), "changed": bool(res.events)}

    @app.post("/hosts/me/launchers", tags=["org"], operation_id="host_launchers")
    def host_launchers(body: TargetModel, request: Request) -> Any:
        """The org root's ``launchers`` environment for this host's target (V3-D60):
        ``{lock_hash, lock_text, error}``. The host's agent builds it and probes its DCCs."""
        from tgzr.orgs.org.auth import system_principal
        from tgzr.orgs.org.builtin.environments import PERM_READ, PERM_RESOLVE

        host = enrolled_host(org, *_basic(request))
        if host is None:
            return _refuse("unknown or removed host")
        who = system_principal(f"host:{host.name}", (PERM_READ, PERM_RESOLVE))
        params = ContextParams(entity_id=None, profile="launchers", target=body)
        result = org.queries.run(who, "environments", "context", params)
        lock_hash = result.lock_hash
        return {
            "lock_hash": lock_hash,
            "lock_text": org.environments.lock_text(lock_hash) if lock_hash else None,
            "error": result.error,
        }

    @app.post("/reactors/{name}/token", tags=["org"], operation_id="reactor_token")
    def reactor_token(name: str, request: Request) -> Any:
        host = enrolled_host(org, *_basic(request))
        if host is None:
            return _refuse("unknown or removed host")
        reactor = next((r for r in lan_reactors(org) if r.name == name), None)
        if reactor is None:
            return _refuse(f"no reactor {name!r} declared placement: lan", 403)
        org.service_book.refresh()
        if org.service_book.by_id(reactor.service_id) is None:
            return _refuse(f"reactor {name!r}: its service is removed", 403)
        token, expires = org.service_tokens.issue(
            reactor.service_id, app=f"reactor:{name}@{host.name}", reactor=name, host=host.name
        )
        expires_in = max(0, int((expires - datetime.now(UTC)).total_seconds()))
        return JSONResponse(
            {"access_token": token, "token_type": "Bearer", "expires_in": expires_in},
            headers={"Cache-Control": "no-store"},
        )

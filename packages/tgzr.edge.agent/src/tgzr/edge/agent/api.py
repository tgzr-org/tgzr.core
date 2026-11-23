"""The agent's local API (HTTP on 127.0.0.1, behind the shared guard).

| Endpoint | Purpose |
|---|---|
| ``GET /tokens/{org}`` | Access token for an org (token broker); ``POST /tokens/invalidate {org, token}``: the org refused it |
| ``POST /environments/ensure`` | ``{org, lock_hash | context}``: build if missing; JSON, or SSE progress with ``Accept: text/event-stream`` |
| ``GET /environments`` | hash, kind, size, last used, pinned, in use |
| ``POST /environments/gc`` | ``{budget_gb?, dry_run?}``: remove unused environments |
| ``POST /environments/{hash}/pin`` / ``DELETE`` | pin, unpin |
| ``POST /run`` | ``{org, entity_id, profile, dcc?, argv, cwd?, env?, detach?}`` |
| ``GET /processes`` / ``POST /processes/{id}`` | tracked processes / give the pid of a ``detach: false`` run |
| ``POST /signin`` / ``POST /signout`` | ``{org}``: PKCE sign-in in the agent; sign out |
| ``GET /clients``, ``POST /clients/{org}/start|stop`` | managed org clients: milestone M5 (501 until then) |

Callers authenticate with a bearer secret (:mod:`tgzr.libs.localserver.guard`):
the per-user secret (the ``tgzr`` command line) or a per-process secret. A
spawned process may only ask for its own org's tokens.
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import AsyncIterator, Callable
from typing import Any

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route
from tgzr.libs.localserver import Principal

from .agent import Agent, Offline
from .broker import NotSignedIn
from .org_api import OrgRefused, OrgUnreachable
from .policy import PolicyRefused
from .store import BuildFailed, EnvInfo

__all__ = ["create_app"]


def _error(e: Exception) -> JSONResponse:
    if isinstance(e, BuildFailed):
        return JSONResponse(
            {"error": str(e), "details": e.details[-2000:], "log": str(e.log_path or "")}, status_code=422
        )
    if isinstance(e, PolicyRefused):
        return JSONResponse({"error": str(e)}, status_code=403)
    if isinstance(e, NotSignedIn):
        return JSONResponse({"error": str(e)}, status_code=401)
    if isinstance(e, Offline | OrgUnreachable):
        return JSONResponse({"error": str(e)}, status_code=503)
    if isinstance(e, OrgRefused):
        return JSONResponse({"error": str(e)}, status_code=502)
    if isinstance(e, ValueError | KeyError):
        return JSONResponse({"error": str(e)}, status_code=400)
    raise e


def _principal(request: Request) -> Principal:
    return request.scope.get("state", {}).get("principal") or Principal("anonymous")


def _user_only(request: Request) -> JSONResponse | None:
    if _principal(request).kind != "user":
        return JSONResponse({"error": "only the tgzr command line may do this"}, status_code=403)
    return None


async def _body(request: Request) -> dict[str, Any]:
    try:
        data = await request.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _env_payload(info: EnvInfo) -> dict[str, Any]:
    return {"status": info.status, **info.summary(), "python": str(info.python or "")}


def create_app(agent: Agent) -> Starlette:
    async def health(request: Request) -> Response:
        return JSONResponse({"ok": True})

    async def tokens(request: Request) -> Response:
        org = request.path_params["org"]
        if "://" not in org and request.query_params.get("org"):
            org = request.query_params["org"]
        principal = _principal(request)
        if principal.kind == "process" and principal.attrs.get("org", "").rstrip("/") != org.rstrip("/"):
            # Other orgs' tokens need the edge requirements' declared connection (identity.md): M5.
            return JSONResponse({"error": "this process may only get its own org's tokens"}, status_code=403)
        try:
            token = await run_in_threadpool(agent.broker.access_token, org)
        except Exception as e:  # noqa: BLE001
            return _error(e)
        return JSONResponse({"access_token": token, "token_type": "Bearer"}, headers={"cache-control": "no-store"})

    async def invalidate(request: Request) -> Response:
        data = await _body(request)
        org, token = str(data.get("org") or ""), str(data.get("token") or "")
        principal = _principal(request)
        if principal.kind == "process" and principal.attrs.get("org", "").rstrip("/") != org.rstrip("/"):
            return JSONResponse({"error": "this process may only manage its own org's tokens"}, status_code=403)
        await run_in_threadpool(agent.broker.invalidate, org, token or None)
        return JSONResponse({"org": org, "invalidated": True})

    def _ensure_call(data: dict[str, Any]) -> Callable[[Callable[[str], None]], dict[str, Any]]:
        org = str(data.get("org") or "")
        if not org:
            raise ValueError("org is required")

        def call(progress: Callable[[str], None]) -> dict[str, Any]:
            if data.get("lock_hash"):
                info = agent.ensure(
                    org,
                    str(data["lock_hash"]),
                    kind=str(data.get("kind") or "venv"),
                    interpreter=str(data.get("interpreter") or ""),
                    lock_text=data.get("lock_text"),
                    progress=progress,
                )
                return _env_payload(info)
            ctx = data.get("context")
            if not isinstance(ctx, dict) or not ctx.get("entity_id"):
                raise ValueError("give lock_hash or context {entity_id, profile}")
            answer, info, note = agent.ensure_context(
                org, str(ctx["entity_id"]), str(ctx.get("profile") or "python"), dcc=ctx.get("dcc"), progress=progress
            )
            return {**_env_payload(info), "spec_hash": answer.spec_hash, "note": note}

        return call

    async def ensure(request: Request) -> Response:
        data = await _body(request)
        try:
            call = _ensure_call(data)
        except ValueError as e:
            return _error(e)
        if "text/event-stream" not in request.headers.get("accept", ""):
            try:
                return JSONResponse(await run_in_threadpool(call, lambda _m: None))
            except Exception as e:  # noqa: BLE001
                return _error(e)

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

        def work() -> None:
            def progress(msg: str) -> None:
                loop.call_soon_threadsafe(queue.put_nowait, ("progress", {"message": msg}))

            try:
                result = call(progress)
                loop.call_soon_threadsafe(queue.put_nowait, ("result", result))
            except Exception as e:  # noqa: BLE001
                try:
                    response = _error(e)
                    payload = json.loads(bytes(response.body))
                except Exception:  # noqa: BLE001
                    payload = {"error": f"unexpected error: {e}"}
                loop.call_soon_threadsafe(queue.put_nowait, ("error", payload))

        threading.Thread(target=work, name="agent-ensure", daemon=True).start()

        async def events() -> AsyncIterator[bytes]:
            while True:
                event, payload = await queue.get()
                yield f"event: {event}\ndata: {json.dumps(payload)}\n\n".encode()
                if event in ("result", "error"):
                    return

        return StreamingResponse(events(), media_type="text/event-stream", headers={"cache-control": "no-store"})

    async def environments(request: Request) -> Response:
        return JSONResponse({"environments": await run_in_threadpool(agent.environments)})

    async def gc(request: Request) -> Response:
        data = await _body(request)
        budget = data.get("budget_gb")
        result = await run_in_threadpool(
            lambda: agent.gc(budget_gb=None if budget is None else float(budget), dry_run=bool(data.get("dry_run")))
        )
        return JSONResponse(result.to_json())

    async def pin(request: Request) -> Response:
        if denied := _user_only(request):
            return denied
        lock_hash = request.path_params["lock_hash"]
        try:
            agent.store.pin(lock_hash, request.method == "POST")
        except ValueError as e:
            return _error(e)
        return JSONResponse({"hash": lock_hash, "pinned": request.method == "POST"})

    async def run(request: Request) -> Response:
        data = await _body(request)
        try:
            argv = [str(a) for a in data.get("argv") or []]
            kwargs: dict[str, Any] = {
                "cwd": data.get("cwd"),
                "env": {str(k): str(v) for k, v in (data.get("env") or {}).items()},
                "dcc": data.get("dcc"),
            }
            args = (str(data["org"]), str(data["entity_id"]), str(data.get("profile") or "python"), argv)
            if data.get("detach", True):
                record, note = await run_in_threadpool(lambda: agent.run(*args, **kwargs))
                return JSONResponse({**record.to_json(), "note": note})
            if denied := _user_only(request):  # the plan carries a secret: the command line spawns it itself
                return denied
            plan = await run_in_threadpool(lambda: agent.prepare_run(*args, **kwargs))
            return JSONResponse(plan.to_json())
        except Exception as e:  # noqa: BLE001
            return _error(e)

    async def processes(request: Request) -> Response:
        return JSONResponse({"processes": [p.to_json() for p in agent.processes()]})

    async def attach(request: Request) -> Response:
        if denied := _user_only(request):
            return denied
        data = await _body(request)
        try:
            record = agent.attach(request.path_params["id"], int(data["pid"]))
        except (KeyError, ValueError, TypeError) as e:
            return JSONResponse({"error": f"no such run or bad pid: {e}"}, status_code=404)
        return JSONResponse(record.to_json())

    async def signin(request: Request) -> Response:
        if denied := _user_only(request):
            return denied
        org = str((await _body(request)).get("org") or "")
        try:
            await run_in_threadpool(agent.broker.sign_in, org)
        except Exception as e:  # noqa: BLE001
            return JSONResponse({"error": str(e)}, status_code=400)
        return JSONResponse({"org": org, "signed_in": True})

    async def signout(request: Request) -> Response:
        if denied := _user_only(request):
            return denied
        org = str((await _body(request)).get("org") or "")
        await run_in_threadpool(agent.broker.sign_out, org)
        return JSONResponse({"org": org, "signed_in": False})

    async def clients(request: Request) -> Response:
        if request.method == "GET":
            return JSONResponse({"clients": []})
        return JSONResponse(
            {"error": "managed org clients come with tgzr.edge.desktop (milestone M5)"}, status_code=501
        )

    routes = [
        Route("/health", health),
        Route("/tokens/invalidate", invalidate, methods=["POST"]),
        Route("/tokens/{org:path}", tokens),
        Route("/environments/ensure", ensure, methods=["POST"]),
        Route("/environments", environments),
        Route("/environments/gc", gc, methods=["POST"]),
        Route("/environments/{lock_hash}/pin", pin, methods=["POST", "DELETE"]),
        Route("/run", run, methods=["POST"]),
        Route("/processes", processes),
        Route("/processes/{id}", attach, methods=["POST"]),
        Route("/signin", signin, methods=["POST"]),
        Route("/signout", signout, methods=["POST"]),
        Route("/clients", clients),
        Route("/clients/{org:path}/start", clients, methods=["POST"]),
        Route("/clients/{org:path}/stop", clients, methods=["POST"]),
    ]
    return Starlette(routes=routes)

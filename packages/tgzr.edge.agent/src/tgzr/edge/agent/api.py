"""The agent's local API (HTTP on 127.0.0.1, behind the shared guard).

| Endpoint | Purpose |
|---|---|
| ``GET /tokens/{org}`` | Access token for an org (token broker); ``POST /tokens/invalidate {org, token}``: the org refused it |
| ``POST /environments/ensure`` | ``{org, lock_hash | context}``: build if missing; JSON, or SSE progress with ``Accept: text/event-stream`` |
| ``GET /environments`` | hash, kind, size, last used, pinned, in use |
| ``POST /environments/gc`` | ``{budget_gb?, dry_run?}``: remove unused environments |
| ``POST /environments/{hash}/pin`` / ``DELETE`` | pin, unpin |
| ``POST /launchers`` | ``{org, entity_id | lock_hash (+ lock_text), refresh?}``: the launcher catalog (V3-D60) |
| ``POST /run`` | ``{org, entity_id, profile, dcc?, argv, cwd?, env?, detach?, background?, entry?, lock_hash?}`` (V3-D52; ``lock_hash``: a farm job's environment) |
| ``GET /processes`` / ``POST /processes/{id}`` | tracked processes / give the pid (or the exit code) of a ``detach: false`` run |
| ``GET /processes/{id}?wait=<s>`` | one run's record (also ended, after an agent restart): ``ended_at``, ``exit_code``, ``output``, ``result``; ``wait`` long-polls for the end |
| ``POST /spawn`` | ``{org, entity_id, argv, env_ops?, cwd?, label?, background?, entry?}``: a generic run, decided by the caller (Native Apps, V3-D61); ``TGZR_RUN_RESULT`` in its environment |
| ``GET /processes?org=<url>&history=1`` | one org's runs, alive and ended, newest first (an org client: always its own org) |
| ``POST /processes/{id}/terminate`` | end a run and its process group (killed after a grace delay) |
| ``GET /processes/{id}/output?from=<offset>`` | a run's output from a byte offset: ``text``, ``next``, ``size``, ``alive`` |
| ``POST /signin`` / ``POST /signout`` | ``{org}``: PKCE sign-in in the agent; sign out (also org clients) |
| ``POST /clients/overlay``, ``POST /clients/restart`` | ``{org, packages}`` / ``{org}``: the user's packages overlay; restart (an org client: its own org only) |
| ``GET /clients``, ``POST /clients/{org}/start|stop|link|shown`` | managed org clients (``CLIENT_PROTOCOL.md``); ``GET`` rows add ``signed_in`` |
| ``GET|POST /clients/settings`` | the warm clients budget (V3-D35) |
| ``GET /clients/events`` | SSE for the desktop: ``clients``, ``host``, ``open``, ``closing`` (the agent's exit; the stream ends after ``done``) |
| ``POST /shutdown`` | ``{force}``: stop every org client at once (``force``: kill them), then the agent; answers at once |
| ``POST /clients/ready|failed|host`` | from a client process (its per-process secret) |
| ``POST /clients/host/{id}/reply``, ``POST /desktop/open`` | from the desktop |

Callers authenticate with a bearer secret (:mod:`tgzr.libs.localserver.guard`):
the per-user secret (the ``tgzr`` command line) or a per-process secret. A
spawned process may only ask for its own org's tokens.
"""

from __future__ import annotations

import asyncio
import json
import logging
import platform
import queue
import threading
import time
from collections.abc import AsyncIterator, Callable
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as dist_version
from typing import Any

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route
from tgzr.libs.localserver import Principal

from .agent import Agent, Offline
from .broker import NotSignedIn
from .clients import NoDesktop
from .dcc import DccNotInstalled, LauncherProbeFailed, UnknownDcc, catalog_for_lock, launcher_catalog
from .org_api import OrgRefused, OrgUnreachable
from .policy import PolicyRefused
from .store import BuildFailed, EnvInfo
from .ui_envs import ClientStartFailed

__all__ = ["create_app"]

_log = logging.getLogger(__name__)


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
    if isinstance(e, ClientStartFailed):
        return JSONResponse({"error": str(e)}, status_code=500)
    if isinstance(e, NoDesktop):
        return JSONResponse({"error": str(e)}, status_code=409)
    if isinstance(e, DccNotInstalled | UnknownDcc):
        return JSONResponse({"error": str(e)}, status_code=409)
    if isinstance(e, LauncherProbeFailed):
        return JSONResponse({"error": str(e)}, status_code=422)
    if isinstance(e, PermissionError):
        return JSONResponse({"error": str(e)}, status_code=403)
    if isinstance(e, TimeoutError):
        return JSONResponse({"error": str(e)}, status_code=504)
    if isinstance(e, ValueError | KeyError):
        return JSONResponse({"error": str(e)}, status_code=400)
    # Unexpected: the traceback goes to the agent's log (server.log_to_file), the caller
    # gets what failed instead of a bare "Internal Server Error" (or a reset connection).
    _log.error("unexpected error: %s", e, exc_info=e)
    return JSONResponse({"error": f"{type(e).__name__}: {e}"}, status_code=500)


def _principal(request: Request) -> Principal:
    return request.scope.get("state", {}).get("principal") or Principal("anonymous")


def _user_only(request: Request) -> JSONResponse | None:
    if _principal(request).kind != "user":
        return JSONResponse({"error": "only the tgzr command line may do this"}, status_code=403)
    return None


def _user_or_client(request: Request, own_org: str | None = None) -> JSONResponse | None:
    """The command line, the desktop, or a managed org client (``client="1"``);
    with ``own_org``, a client only for its own org. Other spawned processes are refused."""
    principal = _principal(request)
    if principal.kind == "user":
        return None
    if principal.kind == "process" and principal.attrs.get("client") == "1":
        if own_org is None or principal.attrs.get("org", "").rstrip("/") == own_org.rstrip("/"):
            return None
        return JSONResponse({"error": "an org client may only do this for its own org"}, status_code=403)
    return JSONResponse({"error": "only the tgzr desktop or an org client may do this"}, status_code=403)


async def _body(request: Request) -> dict[str, Any]:
    try:
        data = await request.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _whole_utf8(data: bytes, nxt: int) -> tuple[bytes, int]:
    """``data`` without a UTF-8 character cut at its end (read again from ``nxt``)."""
    for cut in range(min(3, len(data)) + 1):
        try:
            (data[: len(data) - cut] if cut else data).decode("utf-8")
        except UnicodeDecodeError:
            continue
        return (data[: len(data) - cut] if cut else data), nxt - cut
    return data, nxt  # not UTF-8 at all: decoded with replacements


def _env_payload(info: EnvInfo) -> dict[str, Any]:
    return {"status": info.status, **info.summary(), "python": str(info.python or "")}


SHOWN_DISTRIBUTIONS = ("tgzr.edge.desktop", "tgzr.edge.agent", "tgzr.edge.home_manager")
"""What ``GET /health`` reports in ``versions``: the tgzr install the agent runs in (the
``tgzr`` command is ``tgzr.edge.desktop``); a distribution not installed is left out."""


def installed_versions() -> dict[str, str]:
    found: dict[str, str] = {}
    for name in SHOWN_DISTRIBUTIONS:
        try:
            found[name] = dist_version(name)
        except PackageNotFoundError:
            continue
    return found


def create_app(agent: Agent) -> Starlette:
    async def health(request: Request) -> Response:
        from ._version import __version__

        return JSONResponse(
            {"ok": True, "version": __version__, "versions": installed_versions(), "python": platform.python_version()}
        )

    async def _connection_refused(principal: Any, org: str, app: str) -> Response | None:
        """A service connection (cross-org.md): another org's token for one app, only for
        the org client of an org that declares that connection. ``tgzr run`` and DCC
        processes never get one (the client hands it to the declared app only)."""
        home_org = principal.attrs.get("org", "").rstrip("/")
        if principal.attrs.get("client") != "1":
            return JSONResponse(
                {
                    "error": f"only the org client of {home_org} may use its service connections: "
                    "a process may only get its own org's tokens"
                },
                status_code=403,
            )
        try:
            allowed = await run_in_threadpool(agent.connections.allowed, home_org, org, app)
        except Exception as e:  # noqa: BLE001
            return _error(e)
        if not allowed:
            return JSONResponse(
                {
                    "error": f"{home_org} declares no service connection to {org} for app {app or '(none)'}: "
                    "a process may only get its own org's tokens"
                },
                status_code=403,
            )
        return None

    async def tokens(request: Request) -> Response:
        org = request.path_params["org"]
        if "://" not in org and request.query_params.get("org"):
            org = request.query_params["org"]
        principal = _principal(request)
        if principal.kind == "process" and principal.attrs.get("org", "").rstrip("/") != org.rstrip("/"):
            refused = await _connection_refused(principal, org, request.query_params.get("for_app", ""))
            if refused is not None:
                return refused
        try:
            token = await run_in_threadpool(agent.broker.access_token, org)
        except Exception as e:  # noqa: BLE001
            return _error(e)
        return JSONResponse({"access_token": token, "token_type": "Bearer"}, headers={"cache-control": "no-store"})

    async def policy(request: Request) -> Response:
        """The managing org (``recorded``: chosen explicitly or recorded as the first org, not
        guessed), the publishers it accepts (best effort: ``accepted`` is None and ``error`` says
        why when it cannot be read), and the approvals of an unmanaged home."""
        managing = agent.managing.get()
        recorded, _ = agent.managing.recorded()
        body: dict[str, Any] = {
            "managed_by": managing,
            "recorded": recorded,
            "approvals": agent.publisher_policy.approvals(),
            "accepted": None,
        }
        if managing:
            try:
                answer = await run_in_threadpool(agent.publisher_policy.policy, managing)
                body["accepted"] = dict(answer.get("accepted") or {})
                body["org_name"] = answer.get("org") or managing
            except Exception as e:  # noqa: BLE001 - shown in the Manage view
                body["error"] = str(e)
        return JSONResponse(body)

    async def set_managed_by(request: Request) -> Response:
        """``{org}``: the org whose publisher policy this home follows; null: unmanaged."""
        refused = _user_only(request)
        if refused is not None:
            return refused
        data = await _body(request)
        org = data.get("org")
        if org is not None and "://" not in str(org):
            return JSONResponse({"error": "give the org's URL, or null for an unmanaged home"}, status_code=400)
        agent.managing.set(str(org) if org else None)
        agent.publisher_policy.invalidate()
        return JSONResponse({"managed_by": agent.managing.get()})

    async def revoke(request: Request) -> Response:
        """``{url}``: forget an approved publisher (unmanaged homes)."""
        refused = _user_only(request)
        if refused is not None:
            return refused
        data = await _body(request)
        removed = agent.publisher_policy.revoke(str(data.get("url") or ""))
        return JSONResponse({"revoked": removed})

    async def approve(request: Request) -> Response:
        """``{url, name}``: the user approves a publisher (homes without a managing org)."""
        refused = _user_only(request)
        if refused is not None:
            return refused
        data = await _body(request)
        url = str(data.get("url") or "")
        if "://" not in url:
            return JSONResponse({"error": "give the index url"}, status_code=400)
        agent.publisher_policy.approve(url, str(data.get("name") or ""))
        return JSONResponse({"approved": url})

    async def invalidate(request: Request) -> Response:
        data = await _body(request)
        org, token = str(data.get("org") or ""), str(data.get("token") or "")
        principal = _principal(request)
        if principal.kind == "process" and principal.attrs.get("org", "").rstrip("/") != org.rstrip("/"):
            if not data.get("for_app"):
                return JSONResponse({"error": "this process may only manage its own org's tokens"}, status_code=403)
            refused = await _connection_refused(principal, org, str(data["for_app"]))
            if refused is not None:
                return refused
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
                    token=str(data["job_token"]) if data.get("job_token") else None,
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

    async def launchers(request: Request) -> Response:
        """The launcher catalog of a context's ``launchers`` profile, or of a lock (V3-D60)."""
        data = await _body(request)
        org = str(data.get("org") or "")
        refresh = bool(data.get("refresh"))
        try:
            if not org:
                raise ValueError("org is required")
            if data.get("lock_hash"):
                lock_hash, lock_text = str(data["lock_hash"]), data.get("lock_text")
                catalog = await run_in_threadpool(
                    lambda: catalog_for_lock(agent, org, lock_hash, lock_text, refresh=refresh)
                )
            elif data.get("entity_id"):
                entity_id = str(data["entity_id"])
                catalog = await run_in_threadpool(lambda: launcher_catalog(agent, org, entity_id, refresh=refresh))
            else:
                raise ValueError("give entity_id or lock_hash")
        except Exception as e:  # noqa: BLE001
            return _error(e)
        return JSONResponse(catalog.model_dump(mode="json"))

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
                "background": bool(data.get("background")),
                "entry": str(data["entry"]) if data.get("entry") else None,
                "lock_hash": str(data["lock_hash"]) if data.get("lock_hash") else None,
                "job_token": str(data["job_token"]) if data.get("job_token") else None,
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
        principal = _principal(request)
        org = request.query_params.get("org") or None
        if principal.kind == "process" and principal.attrs.get("client") == "1":
            org = principal.attrs.get("org") or ""  # an org client sees its own org's runs only
        if request.query_params.get("history") or org is not None:
            records = await run_in_threadpool(lambda: agent.runs(org))
        else:
            records = agent.processes()
        return JSONResponse({"processes": [p.to_json() for p in records]})

    def _run_of(request: Request) -> Any:
        """The run of the path, when the caller may act on it (the command line, or the
        org client of the run's org); a JSONResponse otherwise."""
        try:
            record = agent.process(request.path_params["id"])
        except KeyError:
            return JSONResponse({"error": f"no such run: {request.path_params['id']}"}, status_code=404)
        if denied := _user_or_client(request, own_org=record.org):
            return denied
        return record

    async def spawn(request: Request) -> Response:
        data = await _body(request)
        try:
            org = str(data["org"])
            if denied := _user_or_client(request, own_org=org):
                return denied
            record = await run_in_threadpool(
                lambda: agent.spawn_command(
                    org,
                    str(data.get("entity_id") or ""),
                    [str(a) for a in data.get("argv") or []],
                    env_ops=list(data.get("env_ops") or []),
                    cwd=str(data["cwd"]) if data.get("cwd") else None,
                    label={str(k): str(v) for k, v in (data.get("label") or {}).items()},
                    background=bool(data.get("background")),
                    entry=str(data["entry"]) if data.get("entry") else None,
                )
            )
        except Exception as e:  # noqa: BLE001
            return _error(e)
        return JSONResponse(record.to_json())

    async def terminate(request: Request) -> Response:
        record = await run_in_threadpool(_run_of, request)
        if isinstance(record, Response):
            return record
        record = await run_in_threadpool(agent.terminate, record.id)
        return JSONResponse(record.to_json())

    async def output(request: Request) -> Response:
        record = await run_in_threadpool(_run_of, request)
        if isinstance(record, Response):
            return record
        try:
            start = int(request.query_params.get("from") or 0)
        except ValueError:
            return JSONResponse({"error": "from: a byte offset expected"}, status_code=400)
        data, nxt, size = await run_in_threadpool(agent.output, record.id, start)
        data, nxt = _whole_utf8(data, nxt)
        return JSONResponse(
            {"text": data.decode("utf-8", errors="replace"), "next": nxt, "size": size, "alive": record.alive()}
        )

    async def attach(request: Request) -> Response:
        if denied := _user_only(request):
            return denied
        data = await _body(request)
        try:
            pid = int(data["pid"]) if data.get("pid") is not None else None
            code = int(data["exit_code"]) if data.get("exit_code") is not None else None
            if pid is None and code is None:
                raise ValueError("give pid or exit_code")
            record = agent.attach(request.path_params["id"], pid, code)
        except (KeyError, ValueError, TypeError) as e:
            return JSONResponse({"error": f"no such run or bad pid: {e}"}, status_code=404)
        return JSONResponse(record.to_json())

    async def process(request: Request) -> Response:
        """One run; ``?wait=<seconds>`` (at most 60) answers as soon as it ended."""
        run_id = request.path_params["id"]
        try:
            wait = min(60.0, max(0.0, float(request.query_params.get("wait") or 0)))
        except ValueError:
            return JSONResponse({"error": "wait: seconds expected"}, status_code=400)
        deadline = time.monotonic() + wait
        while True:
            try:
                record = await run_in_threadpool(agent.process, run_id)
            except KeyError:
                return JSONResponse({"error": f"no such run: {run_id}"}, status_code=404)
            if record.ended_at is not None or time.monotonic() >= deadline:
                return JSONResponse(record.to_json())
            await asyncio.sleep(0.2)

    async def signin(request: Request) -> Response:
        if denied := _user_or_client(request):
            return denied
        org = str((await _body(request)).get("org") or "")
        try:
            await run_in_threadpool(agent.broker.sign_in, org)
        except Exception as e:  # noqa: BLE001
            return JSONResponse({"error": str(e)}, status_code=400)
        return JSONResponse({"org": org, "signed_in": True})

    async def signout(request: Request) -> Response:
        if denied := _user_or_client(request):
            return denied
        org = str((await _body(request)).get("org") or "")
        await run_in_threadpool(agent.broker.sign_out, org)
        return JSONResponse({"org": org, "signed_in": False})

    async def clients(request: Request) -> Response:
        if denied := _user_or_client(request):
            return denied

        def rows() -> list[dict[str, Any]]:
            # signed_in reads the token store (the keyring): here only, not in the "clients"
            # events, which are published on every change.
            out = []
            for row in agent.clients.rows():
                try:
                    signed_in: bool | None = agent.broker.signed_in(row["org"])
                except Exception:  # noqa: BLE001 - a locked or missing keyring: unknown
                    signed_in = None
                out.append({**row, "signed_in": signed_in})
            return out

        return JSONResponse({"clients": await run_in_threadpool(rows)})

    def _org(request: Request) -> str:
        org = request.path_params["org"]
        return org if "://" in org else request.query_params.get("org", org)

    async def client_start(request: Request) -> Response:
        if denied := _user_or_client(request):
            return denied
        data, org = await _body(request), _org(request)

        def call() -> dict[str, Any]:
            c = agent.clients.start(
                org,
                window=str(data.get("window") or "none"),
                reload=bool(data.get("reload")),
                dev_repo=data.get("dev_repo") or None,
                desktop=bool(data.get("desktop", True)),
            )
            return {**c.row(agent.clients.dcc_sessions(org)), "launch_url": agent.clients.launch_url(org)}

        try:
            return JSONResponse(await run_in_threadpool(call))
        except Exception as e:  # noqa: BLE001
            return _error(e)

    async def client_stop(request: Request) -> Response:
        if denied := _user_or_client(request):
            return denied
        c = await run_in_threadpool(agent.clients.stop, _org(request), "stopped by the user")
        return JSONResponse(c.row())

    async def client_overlay(request: Request) -> Response:
        data = await _body(request)
        org = str(data.get("org") or "")
        if denied := _user_or_client(request, own_org=org):
            return denied
        packages = data.get("packages")
        if not org or not isinstance(packages, list):
            return JSONResponse({"error": "give org and packages (a list of requirements)"}, status_code=400)
        try:
            lock_hash = await run_in_threadpool(agent.clients.set_overlay, org, [str(p) for p in packages])
        except Exception as e:  # noqa: BLE001
            return _error(e)
        return JSONResponse({"org": org, "lock_hash": lock_hash})

    async def client_restart(request: Request) -> Response:
        org = str((await _body(request)).get("org") or "")
        if denied := _user_or_client(request, own_org=org):
            return denied
        if not org:
            return JSONResponse({"error": "org is required"}, status_code=400)
        agent.clients.restart_in_background(org)
        return JSONResponse({"org": org, "restarting": True}, status_code=202)

    async def client_link(request: Request) -> Response:
        if denied := _user_only(request):
            return denied
        try:
            return JSONResponse({"launch_url": await run_in_threadpool(agent.clients.launch_url, _org(request))})
        except Exception as e:  # noqa: BLE001
            return _error(e)

    async def client_shown(request: Request) -> Response:
        if denied := _user_only(request):
            return denied
        data, org = await _body(request), _org(request)
        c = await run_in_threadpool(agent.clients.set_shown, org, bool(data.get("shown", True)))
        return JSONResponse(c.row(agent.clients.dcc_sessions(org)))

    async def client_settings(request: Request) -> Response:
        if request.method == "GET":
            return JSONResponse(agent.clients.settings.to_json())
        if denied := _user_only(request):
            return denied
        data = await _body(request)
        try:
            return JSONResponse((await run_in_threadpool(agent.clients.set_settings, data)).to_json())
        except Exception as e:  # noqa: BLE001
            return _error(e)

    async def client_ready(request: Request) -> Response:
        data = await _body(request)
        try:
            agent.clients.ready(_principal(request), int(data["port"]), int(data.get("pid") or 0) or None)
        except Exception as e:  # noqa: BLE001
            return _error(e)
        return JSONResponse({"ok": True})

    async def client_failed(request: Request) -> Response:
        data = await _body(request)
        try:
            agent.clients.failed(_principal(request), str(data.get("error") or ""))
        except Exception as e:  # noqa: BLE001
            return _error(e)
        return JSONResponse({"ok": True})

    async def client_host(request: Request) -> Response:
        data = await _body(request)
        raw = data.get("args")
        args: dict[str, Any] = raw if isinstance(raw, dict) else {}
        try:
            result = await run_in_threadpool(
                agent.clients.host_request, _principal(request), str(data.get("op") or ""), args
            )
        except Exception as e:  # noqa: BLE001
            return _error(e)
        return JSONResponse({"result": result})

    async def host_reply(request: Request) -> Response:
        if denied := _user_only(request):
            return denied
        data = await _body(request)
        error = data.get("error")
        ok = agent.clients.host.reply(request.path_params["id"], data.get("result"), str(error) if error else None)
        return JSONResponse({"ok": ok}, status_code=200 if ok else 404)

    async def client_events(request: Request) -> Response:
        if denied := _user_only(request):
            return denied
        hub = agent.clients.hub
        q = hub.subscribe()
        q.put(("clients", {"clients": await run_in_threadpool(agent.clients.rows)}))

        async def events() -> AsyncIterator[bytes]:
            try:
                while True:
                    try:
                        event, payload = await asyncio.to_thread(q.get, True, 15)
                    except queue.Empty:
                        yield b": keep-alive\n\n"
                        continue
                    yield f"event: {event}\ndata: {json.dumps(payload)}\n\n".encode()
                    if event == "closing" and payload.get("done"):
                        return  # the agent exits: an open stream would hold its server's stop
            finally:
                hub.unsubscribe(q)

        return StreamingResponse(events(), media_type="text/event-stream", headers={"cache-control": "no-store"})

    async def shutdown(request: Request) -> Response:
        """Stop the org clients, all at once, then the agent (the desktop's Quit; ``force``:
        kill the clients, its Ctrl-C). Answers at once: ``closing`` events on
        ``GET /clients/events`` follow the clients until they are all stopped."""
        if denied := _user_only(request):
            return denied
        if agent.stop_server is None:
            return JSONResponse({"error": "this agent was not started by `tgzr agent`"}, status_code=409)
        force = bool((await _body(request)).get("force"))
        await run_in_threadpool(lambda: agent.clients.close(force=force, then=agent.stop_server))
        return JSONResponse({"ok": True})

    async def desktop_open(request: Request) -> Response:
        if denied := _user_only(request):
            return denied
        link = str((await _body(request)).get("link") or "")
        if not agent.clients.hub.listeners:
            return JSONResponse({"error": "no desktop window is attached"}, status_code=409)
        agent.clients.hub.publish("open", {"link": link})
        return JSONResponse({"ok": True})

    routes = [
        Route("/health", health),
        Route("/tokens/invalidate", invalidate, methods=["POST"]),
        Route("/policy", policy),
        Route("/policy/approve", approve, methods=["POST"]),
        Route("/policy/managed-by", set_managed_by, methods=["POST"]),
        Route("/policy/revoke", revoke, methods=["POST"]),
        Route("/tokens/{org:path}", tokens),
        Route("/environments/ensure", ensure, methods=["POST"]),
        Route("/environments", environments),
        Route("/environments/gc", gc, methods=["POST"]),
        Route("/environments/{lock_hash}/pin", pin, methods=["POST", "DELETE"]),
        Route("/launchers", launchers, methods=["POST"]),
        Route("/run", run, methods=["POST"]),
        Route("/processes", processes),
        Route("/spawn", spawn, methods=["POST"]),
        Route("/processes/{id}/terminate", terminate, methods=["POST"]),
        Route("/processes/{id}/output", output, methods=["GET"]),
        Route("/processes/{id}", attach, methods=["POST"]),
        Route("/processes/{id}", process, methods=["GET"]),
        Route("/signin", signin, methods=["POST"]),
        Route("/signout", signout, methods=["POST"]),
        Route("/clients", clients),
        Route("/clients/settings", client_settings, methods=["GET", "POST"]),
        Route("/clients/events", client_events),
        Route("/clients/ready", client_ready, methods=["POST"]),
        Route("/clients/failed", client_failed, methods=["POST"]),
        Route("/clients/host", client_host, methods=["POST"]),
        Route("/clients/host/{id}/reply", host_reply, methods=["POST"]),
        Route("/clients/overlay", client_overlay, methods=["POST"]),
        Route("/clients/restart", client_restart, methods=["POST"]),
        Route("/clients/{org:path}/start", client_start, methods=["POST"]),
        Route("/clients/{org:path}/stop", client_stop, methods=["POST"]),
        Route("/clients/{org:path}/link", client_link, methods=["POST"]),
        Route("/clients/{org:path}/shown", client_shown, methods=["POST"]),
        Route("/desktop/open", desktop_open, methods=["POST"]),
        Route("/shutdown", shutdown, methods=["POST"]),
    ]
    return Starlette(routes=routes)

"""The org's HTTP API (api.md, V3-D9, V3-D11).

- ``POST /commands`` and ``POST /queries`` take typed envelopes; module specs
  and their JSON Schemas come from ``/modules``. Typed access comes from module
  contracts (V3-D10), not from OpenAPI, which stays correct but generic.
- Commands accept an ``Idempotency-Key`` (V3-D7).
- Every error is RFC 9457 ``application/problem+json`` with a stable ``type``.
- ``GET /events/stream`` is the SSE subscription (replaces the WebSocket).
"""

from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from tgzr.orgs.contract import (
    IDEMPOTENCY_KEY_HEADER,
    IDEMPOTENT_REPLAYED_HEADER,
    PROBLEM_MEDIA_TYPE,
    CommandEnvelope,
    Problem,
    ProblemCode,
    ProblemError,
    QueryEnvelope,
)
from tgzr.orgs.contract.builtins.reactors import ReactorHeartbeat
from tgzr.orgs.eventstore import (
    AggregateNotFound,
    ConcurrencyError,
    EventFilter,
    IdempotencyKeyReused,
    StoredEvent,
    SubjectErased,
)
from tgzr.orgs.org import __version__
from tgzr.orgs.org.api.access import read_scope, split_csv
from tgzr.orgs.org.api.links import add_links_routes
from tgzr.orgs.org.api.middleware import BodySizeLimit, RateLimit
from tgzr.orgs.org.api.stream import add_stream_route
from tgzr.orgs.org.auth import (
    PERM_BLOBS_READ,
    PERM_BLOBS_WRITE,
    PERM_EVENTS_READ,
    PERM_SUBJECTS_ERASE,
    AuthError,
    Forbidden,
    NotAMember,
    Principal,
)
from tgzr.orgs.org.blobs import BlobRef, BlobStore, BlobStoreUnavailable, BlobTooLarge
from tgzr.orgs.org.builtin.module_changes import PERM_MODULES_ADMIN
from tgzr.orgs.org.bus import ProjectionLagging, UnknownCommand, UnknownPage, UnknownQuery
from tgzr.orgs.org.module_ops import ModuleOps, supervisor_pid
from tgzr.orgs.org.modules.api import CommandRejected
from tgzr.orgs.org.modules.catalog import UpdateChecker
from tgzr.orgs.org.modules.context import OwnershipError
from tgzr.orgs.org.org import Org
from tgzr.orgs.org.projections import ProjectionRebuilding


class CommandResponse(BaseModel):
    """``POST /commands`` answer (api.md)."""

    command_id: str
    aggregate_id: str
    position: int
    events: list[str] = Field(default_factory=list)
    replayed: bool = False


class QueryAnswer(BaseModel):
    """``POST /queries`` answer: the projection position and the result."""

    position: int
    result: Any


class ErasureResponse(BaseModel):
    subject_id: str
    key_existed: bool
    rebuilt: list[str]


class FollowerHealth(BaseModel):
    kind: str
    position: int
    lag: int
    status: str
    attempts: int
    last_error: str | None = None


class HealthResponse(BaseModel):
    """``/health`` (D16, observability.md): unauthenticated, no personal data."""

    status: str  # ok, degraded or down
    database: str  # ok or the error
    followers: dict[str, FollowerHealth]
    dead_letters: int
    errors: dict[str, str]


class ModuleInfo(BaseModel):
    namespace: str
    version: str
    publisher: str
    org_api: str
    description: str


class AuthInfo(BaseModel):
    issuer: str
    audience: str
    client_id: str
    scopes: list[str]  # scopes clients request at sign-in (settings.OIDC_SCOPES, fixed)


class MeResponse(BaseModel):
    kind: str  # user, service or system
    issuer: str
    subject: str
    app: str
    groups: list[str] = Field(default_factory=list[str])  # access groups, direct and nested (V3-D84)
    relations: list[str] = Field(default_factory=list[str])  # relations held on org:self
    permissions: list[str] = Field(default_factory=list[str])  # what those relations grant on org:self
    # What a UI shows, from the IdP's claims and UserInfo (empty/None when it knows nothing).
    name: str = ""
    display_name: str = ""  # name, else the email's local part, else the subject
    preferred_username: str = ""  # the IdP's, else display_name
    picture: str | None = None
    member: str | None = None  # the member id, for a member (V3-D81: apps ask for their own avatar)


class EventTypeDetail(BaseModel):
    type: str
    version: int
    schema_: str = Field(alias="schema", serialization_alias="schema")  # GET /schemas/<type>/v<N>


class AggregateDetail(BaseModel):
    type: str
    read_permission: str
    event_types: list[str]
    events: list[EventTypeDetail] = []
    allowed: bool  # the caller may read it, so /events and /events/stream deliver its events


class CommandDetail(BaseModel):
    command: str  # the envelope's "command": <stream type>.<name>
    aggregate_type: str
    name: str
    description: str
    permission: str
    creates: bool
    method: str
    path: str
    allowed: bool  # for the caller
    payload_schema: dict[str, Any]  # JSON schema of the request body


class QueryDetail(BaseModel):
    query: str  # the envelope's "query": <ns>.<name>
    get_path: str
    name: str
    description: str
    permission: str
    method: str
    path: str
    params_schema: dict[str, Any]  # JSON schema of the query parameters (sent as query string)
    allowed: bool  # for the caller


class PageDetail(BaseModel):
    name: str
    description: str
    permission: str
    method: str
    path: str  # GET returns a tgzr.libs.nice remote_ui document
    allowed: bool  # for the caller


class ReactionDetail(BaseModel):
    name: str
    event_types: list[str]


class ModuleDetail(ModuleInfo):
    requires: list[str]
    edge_requirements: bool = False  # declares home plugins (D48); orgs before D48 do not send it
    aggregates: list[AggregateDetail]
    commands: list[CommandDetail]
    queries: list[QueryDetail]
    pages: list[PageDetail] = []  # optional: orgs before D46 do not send it
    reactions: list[ReactionDetail]
    projections: list[str]


class ModuleChangeRequestInfo(BaseModel):
    id: str
    op: str
    requirement: str | None = None
    namespace: str | None = None
    distribution: str | None = None
    index: str | None = None
    actor: str = ""
    requested_at: str = ""


class ModuleChangeResult(BaseModel):
    id: str
    ok: bool
    request: ModuleChangeRequestInfo
    log: list[str] = Field(default_factory=list)
    error: str | None = None
    backup: str | None = None
    started_at: str = ""
    finished_at: str = ""


class ModuleChangesResponse(BaseModel):
    supervised: bool = Field(description="False: the org runs without its supervisor; module changes need the CLI")
    pending: ModuleChangeRequestInfo | None
    history: list[ModuleChangeResult] = Field(description="Newest first")


class ModuleUpdate(BaseModel):
    namespace: str
    distribution: str | None
    installed: str | None
    latest: str | None
    index: str | None
    error: str | None = Field(description="Why it could not be checked (built in, local, index unreachable)")
    update_available: bool


class LinksInfo(BaseModel):
    # The subject this org's own client authenticates as when it calls a linked org
    # (None: the org has no org identity, so it cannot link).
    org_subject: str | None = None


class InfoResponse(BaseModel):
    org: str
    id: str
    version: str
    module_api: str
    client_api: str
    organization: str
    modules: list[ModuleInfo]
    auth: AuthInfo
    links: LinksInfo = Field(default_factory=LinksInfo)


_bearer = HTTPBearer(auto_error=False)


def problem_response(problem: Problem, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(problem.body(), status_code=problem.status, headers=headers, media_type=PROBLEM_MEDIA_TYPE)


def _detail(exc: Exception, fallback: str) -> str:
    return str(exc) or fallback


def _error_handlers(app: FastAPI) -> None:
    """Every error is application/problem+json with a stable type (RFC 9457)."""

    def code_handler(code: ProblemCode, fallback: str, headers: dict[str, str] | None = None) -> Callable:
        async def handler(_req: Request, exc: Exception) -> JSONResponse:
            reason = getattr(exc, "reason", None)  # CommandRejected(reason=...), module API 2.3
            extra = {"reason": reason} if isinstance(reason, str) and reason else {}
            return problem_response(Problem.of(code, _detail(exc, fallback), **extra), headers)

        return handler

    async def problem_error(_req: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, ProblemError)
        return problem_response(exc.problem)

    async def forbidden(_req: Request, exc: Exception) -> JSONResponse:
        if isinstance(exc, NotAMember):  # D52: 403 with the reason
            return problem_response(Problem.of(ProblemCode.MEMBERSHIP_REQUIRED, _detail(exc, "membership required")))
        permission = str(exc) or "?"
        obj = getattr(exc, "object", None) or "org:self"
        return problem_response(
            Problem.of(
                ProblemCode.PERMISSION_DENIED,
                getattr(exc, "reason", None) or f"{permission} is needed on {obj}",
                permission=permission,
                object=obj,
            )
        )

    async def validation(_req: Request, exc: Exception) -> JSONResponse:
        errors = exc.errors() if isinstance(exc, (ValidationError, RequestValidationError)) else []
        detail = "; ".join(
            f"{'.'.join(str(x) for x in e.get('loc', ()) if x not in ('body', 'query'))}: {e.get('msg')}"
            for e in errors
        ) or str(exc)
        return problem_response(Problem.of(ProblemCode.VALIDATION, detail, errors=jsonable_encoder(errors)))

    async def http_error(_req: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, StarletteHTTPException)
        code = {
            404: ProblemCode.NOT_FOUND,
            413: ProblemCode.PAYLOAD_TOO_LARGE,
            429: ProblemCode.RATE_LIMITED,
            401: ProblemCode.UNAUTHENTICATED,
            403: ProblemCode.PERMISSION_DENIED,
        }.get(exc.status_code)
        if code is None:
            body = Problem(type="about:blank", title=str(exc.detail), status=exc.status_code, detail=str(exc.detail))
            return problem_response(body, dict(exc.headers or {}))
        return problem_response(Problem.of(code, str(exc.detail)), dict(exc.headers or {}))

    app.add_exception_handler(ProblemError, problem_error)
    app.add_exception_handler(
        AuthError, code_handler(ProblemCode.UNAUTHENTICATED, "unauthenticated", {"WWW-Authenticate": "Bearer"})
    )
    app.add_exception_handler(Forbidden, forbidden)
    app.add_exception_handler(OwnershipError, code_handler(ProblemCode.PERMISSION_DENIED, "not the owning module"))
    app.add_exception_handler(UnknownCommand, code_handler(ProblemCode.NOT_FOUND, "unknown command"))
    app.add_exception_handler(UnknownQuery, code_handler(ProblemCode.NOT_FOUND, "unknown query"))
    app.add_exception_handler(UnknownPage, code_handler(ProblemCode.NOT_FOUND, "unknown page"))
    app.add_exception_handler(AggregateNotFound, code_handler(ProblemCode.NOT_FOUND, "no such aggregate"))
    app.add_exception_handler(ConcurrencyError, code_handler(ProblemCode.CONFLICT, "conflict: reload and retry"))
    app.add_exception_handler(SubjectErased, code_handler(ProblemCode.CONFLICT, "the data subject was erased"))
    app.add_exception_handler(IdempotencyKeyReused, code_handler(ProblemCode.IDEMPOTENCY_KEY_REUSED, "key reused"))
    app.add_exception_handler(CommandRejected, code_handler(ProblemCode.REJECTED, "rejected"))
    app.add_exception_handler(
        ProjectionLagging, code_handler(ProblemCode.PROJECTION_LAGGING, "projection lagging", {"Retry-After": "1"})
    )
    app.add_exception_handler(
        ProjectionRebuilding,
        code_handler(ProblemCode.PROJECTION_REBUILDING, "projection rebuilding", {"Retry-After": "5"}),
    )
    app.add_exception_handler(ValidationError, validation)
    app.add_exception_handler(RequestValidationError, validation)
    app.add_exception_handler(StarletteHTTPException, http_error)


def _job_route(request: Request) -> bool:
    """The routes a job token may use: send a command, read an environment lock."""
    path = request.url.path
    return (request.method == "POST" and path == "/commands") or (
        request.method == "GET" and path.startswith("/locks/")
    )


def create_app(org: Org, *, manage_lifecycle: bool = True) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if manage_lifecycle:
            org.start()
        try:
            yield
        finally:
            if manage_lifecycle:
                org.stop()

    app = FastAPI(
        title=f"tgzr.orgs.org ({org.settings.name})",
        version=__version__,
        lifespan=lifespan,
        description="Org API (api.md). All routes except /health, /info and /schemas need a bearer token: "
        "an OIDC access token of a member, or a service's client-credentials token.",
    )
    app.state.org = org
    _error_handlers(app)

    def principal(
        request: Request,
        creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    ) -> Principal:
        # Sync dependency: runs in the threadpool (JWKS fetch may do I/O).
        if creds is None or creds.scheme.lower() != "bearer":
            raise AuthError("missing bearer token")
        p = org.authenticator.authenticate(creds.credentials, allow_job=True)
        if p.job_id is not None and not _job_route(request):
            # A job token (V3-D33) sends its job's commands and reads locks, nothing else.
            raise Forbidden("its job's commands only (a job token)", request.url.path)
        return p

    Auth = Annotated[Principal, Depends(principal)]

    @app.post("/services/token", tags=["org"], operation_id="service_token")
    async def service_token(request: Request) -> JSONResponse:
        """Exchange an org-issued service credential for a service token (V3-D55): the OAuth
        client-credentials grant, with the client id and secret in HTTP Basic or in the
        form (or JSON) body. No other authentication."""
        import base64

        ctype = request.headers.get("content-type", "")
        form: dict[str, Any] = {}
        if "json" in ctype:
            body = await request.json()
            form = body if isinstance(body, dict) else {}
        elif ctype.startswith("application/x-www-form-urlencoded") or ctype.startswith("multipart/"):
            form = dict(await request.form())
        client_id, secret = str(form.get("client_id") or ""), str(form.get("client_secret") or "")
        basic = request.headers.get("authorization", "")
        if basic.lower().startswith("basic "):
            try:
                from urllib.parse import unquote

                user, _, pwd = base64.b64decode(basic[6:]).decode().partition(":")
                client_id, secret = unquote(user), unquote(pwd)
            except (ValueError, UnicodeDecodeError):
                pass

        def refuse(error: str, detail: str, status: int) -> JSONResponse:
            return JSONResponse({"error": error, "error_description": detail}, status_code=status)

        if form.get("grant_type", "client_credentials") != "client_credentials":
            return refuse("unsupported_grant_type", "only client_credentials", 400)
        rec = org.service_book.check_credential(client_id, secret) if client_id and secret else None
        if rec is None:
            return refuse("invalid_client", "unknown service credential, or a removed service", 401)
        token, expires = org.service_tokens.issue(rec.id, app=rec.client_id)
        expires_in = max(0, int((expires - datetime.now(UTC)).total_seconds()))
        return JSONResponse(
            {"access_token": token, "token_type": "Bearer", "expires_in": expires_in},
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/admin/reactors/{name}/heartbeat", tags=["org"], status_code=204, operation_id="reactor_heartbeat")
    def reactor_heartbeat(name: str, beat: ReactorHeartbeat, p: Auth) -> Response:
        """A declared reactor's heartbeat, every 30 s, by its own service (headless-and-farm.md
        "Running reactors"): kept in a plain table, shown by ``org.reactors``."""
        from tgzr.orgs.org.builtin.reactors import record_heartbeat

        record_heartbeat(org, p, name, beat)
        return Response(status_code=204)

    @app.get("/.well-known/jwks.json", tags=["org"], operation_id="job_token_keys")
    def job_token_keys() -> dict[str, Any]:
        """The public keys of this org's job tokens (V3-D33) and service tokens (V3-D55). No authentication."""
        return {"keys": [*org.job_tokens.jwks()["keys"], org.service_tokens.jwk()]}

    # -- operational ----------------------------------------------------

    @app.get("/health", tags=["org"], response_model=HealthResponse, operation_id="health")
    def health() -> dict[str, Any]:
        return org.health()

    @app.get("/metrics", tags=["org"], include_in_schema=False)
    def metrics_endpoint() -> Response:
        """Prometheus text format, off unless TGZR_TELEMETRY_METRICS_ENABLED (observability.md)."""
        tel = org.telemetry
        if tel is None or tel.prometheus_registry is None:
            raise HTTPException(404, "metrics are off: set TGZR_TELEMETRY_METRICS_ENABLED=true")
        return Response(tel.metrics_text(), media_type="text/plain; version=0.0.4")

    @app.get("/info", tags=["org"], response_model=InfoResponse, operation_id="info")
    def info() -> dict[str, Any]:
        return org.info()

    # -- client introspection (D39) -----------------------------------------

    @app.get("/me", tags=["org"], response_model=MeResponse, operation_id="me")
    def me(p: Auth, creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]) -> dict[str, Any]:
        """Who the token belongs to: groups, relations on org:self and what they grant there."""
        token = creds.credentials if creds is not None else ""
        return {
            **org.authenticator.display_profile(token, p.claims),
            "kind": p.kind,
            "issuer": p.issuer,
            "subject": p.subject,
            "app": p.app,
            "member": _member_of(p),
            **org.access_summary(p),
        }

    def _member_of(p: Principal) -> str | None:
        if p.kind != "user":
            return None
        found = org.member_book.by_identity(p.issuer, p.subject)
        return found.id if found is not None else None

    def _detail(p: Principal, namespace: str) -> dict[str, Any]:
        lm = org.registry.modules.get(namespace)
        if lm is None:
            raise HTTPException(404, f"unknown module {namespace!r}")
        d = lm.module.describe()
        for item in d["commands"] + d["queries"] + d["pages"]:
            item["allowed"] = org.allows(p, item["permission"])
        for agg in d["aggregates"]:
            agg["allowed"] = org.allows(p, agg["read_permission"]) or org.allows(p, PERM_EVENTS_READ)
        return d

    @app.get("/modules", tags=["org"], response_model=list[ModuleDetail], operation_id="modules")
    def modules(p: Auth) -> list[dict[str, Any]]:
        """Installed modules with their commands and queries; ``allowed`` is for the caller."""
        return [_detail(p, ns) for ns in org.registry.modules]

    @app.get("/modules/{namespace}", tags=["org"], response_model=ModuleDetail, operation_id="module")
    def module(namespace: str, p: Auth) -> dict[str, Any]:
        """One installed module (404 if unknown)."""
        return _detail(p, namespace)

    @app.get("/events", tags=["org"], response_model=list[StoredEvent], operation_id="events")
    def events(
        p: Auth,
        response: Response,
        after: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=1000)] = 100,
        event_types: Annotated[list[str] | None, Query()] = None,
        stream_types: Annotated[list[str] | None, Query()] = None,
        stream_ids: Annotated[list[str] | None, Query()] = None,
        access_objects: Annotated[list[str] | None, Query()] = None,
    ) -> list[StoredEvent]:
        """Page through the log after a position: only the events the caller may read.

        The ``Tgzr-Next-After`` header is the position to continue from: past the
        events read, including the ones the caller may not see."""
        requested = EventFilter.of(
            event_types=split_csv(event_types),
            stream_types=split_csv(stream_types),
            stream_ids=split_csv(stream_ids),
            access_objects=split_csv(access_objects),
        )
        head = org.store.max_position()
        scope = read_scope(org, p, requested)
        if scope is None:
            response.headers["Tgzr-Next-After"] = str(max(after, head))
            return []
        page = org.store.read(after=after, limit=limit, filter=scope.filter)
        # A short page means everything up to the head was scanned.
        next_after = page[-1].position if len(page) == limit else max(after, head)
        response.headers["Tgzr-Next-After"] = str(next_after)
        return [e for e in page if scope.allows(e)]

    # -- commands and queries: the envelope (api.md) ---------------------------------

    @app.post("/commands", tags=["org"], response_model=CommandResponse, operation_id="command")
    def command(
        envelope: CommandEnvelope,
        p: Auth,
        response: Response,
        idempotency_key: Annotated[str | None, Header(alias=IDEMPOTENCY_KEY_HEADER, max_length=200)] = None,
    ) -> CommandResponse:
        """Run one command. Send an ``Idempotency-Key`` for calls you may retry."""
        r = org.commands.execute(
            p,
            envelope.stream_type,
            envelope.command_name,
            envelope.payload,
            envelope.aggregate_id,
            idempotency_key=idempotency_key,
            expected_version=envelope.expected_version,
        )
        if r.replayed:
            response.headers[IDEMPOTENT_REPLAYED_HEADER] = "true"
        return CommandResponse(
            command_id=r.command_id,
            aggregate_id=r.aggregate_id,
            position=r.position,
            events=list(r.events),
            replayed=r.replayed,
        )

    @app.post("/queries", tags=["org"], response_model=QueryAnswer, operation_id="query")
    def query(envelope: QueryEnvelope, p: Auth) -> dict[str, Any]:
        """Run one query; ``min_position`` waits for its projections (503 after 2 s)."""
        ns, _, name = envelope.query.rpartition(".")  # the namespace is everything before the last dot
        result = org.queries.run(p, ns, name, envelope.params, envelope.min_position)
        return {"position": org.queries.position(ns, name), "result": jsonable_encoder(result)}

    @app.get("/queries/{namespace}/{name}", tags=["org"], operation_id="query_get")
    def query_get(namespace: str, name: str, request: Request, p: Auth) -> Any:
        """The same query with flat params in the query string (browser-friendly)."""
        params = {k: v for k, v in request.query_params.items() if k != "min_position"}
        raw_min = request.query_params.get("min_position")
        try:
            min_position = int(raw_min) if raw_min else None
        except ValueError as e:
            raise ProblemError.of(ProblemCode.VALIDATION, "min_position must be an integer") from e
        return jsonable_encoder(org.queries.run(p, namespace, name, params, min_position))

    @app.get("/pages/{namespace}/{name}", tags=["org"], operation_id="page")
    def page(namespace: str, name: str, p: Auth) -> dict[str, Any]:
        """A module page: a tgzr.libs.nice remote_ui document (D46)."""
        return org.pages.render(p, namespace, name)

    @app.get("/schemas/{event_type}/v{version}", tags=["org"], operation_id="event_schema")
    def event_schema(event_type: str, version: int) -> dict[str, Any]:
        """One event JSON Schema (V3-D8)."""
        from tgzr.orgs.org.event_schemas import schema_document

        doc = schema_document(org, event_type, version)
        if doc is None:
            raise ProblemError.of(ProblemCode.NOT_FOUND, f"no schema for {event_type} v{version}")
        return doc

    @app.get("/locks/{lock_hash}", tags=["org"], operation_id="environment_lock", response_class=PlainTextResponse)
    def environment_lock(lock_hash: str, p: Auth) -> PlainTextResponse:
        """An environment lock's text (V3-D19): a requirements file with hashes. Any
        authenticated principal: locks hold package names and hashes, not data."""
        text = org.environments.lock_text(lock_hash)
        if text is None:
            raise ProblemError.of(ProblemCode.NOT_FOUND, f"no lock {lock_hash}")
        return PlainTextResponse(text, headers={"Cache-Control": "private, max-age=31536000, immutable"})

    @app.post(
        "/admin/subjects/{subject_id}/erase", tags=["org"], response_model=ErasureResponse, operation_id="erase_subject"
    )
    def erase_subject(subject_id: str, p: Auth) -> dict[str, Any]:
        """Crypto-shred a person's personal data. Requires ``org:subjects:erase``."""
        org.require(p, PERM_SUBJECTS_ERASE)
        return org.erase_subject(subject_id)

    # -- module changes (D47) ---------------------------------------------------

    updates = UpdateChecker(org.settings)
    app.state.module_updates = updates

    @app.get(
        "/admin/modules/changes",
        tags=["org"],
        response_model=ModuleChangesResponse,
        operation_id="module_changes",
    )
    def module_changes(p: Auth, limit: Annotated[int, Query(ge=1, le=200)] = 20) -> dict[str, Any]:
        """The pending module change and the latest results. Request one with
        ``POST /commands`` with ``org.ModuleChange.request``. Requires ``org:modules:admin``."""
        org.require(p, PERM_MODULES_ADMIN)
        ops = ModuleOps(org.settings.project_dir)
        pending = ops.pending()
        return {
            "supervised": supervisor_pid() is not None,
            "pending": vars(pending) if pending else None,
            "history": [vars(r) for r in ops.history(limit)],
        }

    @app.get(
        "/admin/modules/updates",
        tags=["org"],
        response_model=list[ModuleUpdate],
        operation_id="module_updates",
    )
    def module_updates(p: Auth, refresh: bool = False) -> list[dict[str, Any]]:
        """Installed modules with the latest version on their index (cached
        for 5 minutes; ``refresh`` asks the indexes again). Requires ``org:modules:admin``."""
        org.require(p, PERM_MODULES_ADMIN)
        return [u.as_dict() for u in updates.check(org.registry, refresh=refresh)]

    # -- optional blob store: without one, both routes refuse clearly -------------

    def blob_store() -> BlobStore:
        """The org's blob store, or a clear refusal when it keeps none."""
        if org.blobs is None:
            raise ProblemError.of(
                ProblemCode.NOT_FOUND, "This org does not store files: its blob store is off (TGZR_ORG_BLOB_STORE)"
            )
        return org.blobs

    @app.post("/blobs", tags=["org"], response_model=BlobRef, status_code=201, operation_id="put_blob")
    async def put_blob(
        request: Request,
        p: Auth,
        for_: Annotated[str | None, Query(alias="for", description="<purpose>@<object> (V3-D79)")] = None,
    ) -> BlobRef:
        """Upload raw bytes (any Content-Type); returns the content address to reference
        from events. With ``for=<purpose>@<object>`` (V3-D79): needs the purpose's write
        permission on the object, and links the blob there. Without: ``org:blobs:write``."""
        store = blob_store()
        link: tuple[str, str] | None = None
        if for_ is None:
            org.require(p, PERM_BLOBS_WRITE)
        else:
            purpose_name, sep, obj = for_.partition("@")
            purpose = org.registry.blob_purposes.get(purpose_name)
            if not sep or not obj or purpose is None:
                known = ", ".join(sorted(org.registry.blob_purposes)) or "none"
                raise ProblemError.of(
                    ProblemCode.VALIDATION, f"for={for_!r}: write <purpose>@<object> with a known purpose ({known})"
                )
            if not org.decide(p, purpose.write, obj).allowed:
                raise Forbidden(purpose.write, obj)
            link = (purpose_name, obj)
        writer = store.begin()
        try:
            async for chunk in request.stream():
                writer.write(chunk)
        except BlobTooLarge as e:
            raise HTTPException(413, str(e)) from e
        except BaseException:
            writer.abort()
            raise
        try:
            ref = writer.commit(request.headers.get("content-type", "application/octet-stream"))
        except BlobStoreUnavailable as e:  # a remote store (s3)
            raise HTTPException(503, str(e)) from e
        if link is not None:
            org.blob_links.link(ref.sha256, link[0], link[1], p.actor, ref.size, ref.content_type)
        return ref

    @app.get("/blobs/{sha256}", tags=["org"], operation_id="get_blob", response_class=StreamingResponse)
    def get_blob(sha256: str, p: Auth) -> StreamingResponse:
        """Download a blob by its SHA-256. Requires ``org:blobs:read``, or the read
        permission of one of the blob's purposes on that link's object (V3-D79)."""
        store = blob_store()
        if not org.allows(p, PERM_BLOBS_READ):
            links = org.blob_links.links(sha256)
            purposes = org.registry.blob_purposes
            if not any(pn in purposes and org.decide(p, purposes[pn].read, obj).allowed for pn, obj in links):
                raise Forbidden(PERM_BLOBS_READ)
        try:
            found = store.open(sha256)
        except BlobStoreUnavailable as e:  # a remote store (s3)
            raise HTTPException(503, str(e)) from e
        if found is None:
            raise HTTPException(404, "no such blob")
        f, ref = found

        def chunks():
            with f:
                while data := f.read(65536):
                    yield data

        return StreamingResponse(
            chunks(),
            media_type=ref.content_type,
            headers={
                "Content-Length": str(ref.size),
                "ETag": f'"{ref.sha256}"',
                "X-Content-Type-Options": "nosniff",
                # V3-D76: a blob opened in a tab never runs scripts on the org's origin (SVG).
                "Content-Security-Policy": "sandbox",
            },
        )

    from tgzr.orgs.org.api.hosts import add_hosts_routes

    add_hosts_routes(app, org, Depends(principal))
    add_stream_route(app, org, Depends(principal))
    from tgzr.orgs.org.api.live import add_live_routes

    add_live_routes(app, org, Depends(principal))
    add_links_routes(app, org, Depends(principal))

    # Order matters: outermost first.
    if org.settings.rate_limit_per_minute > 0:
        app.add_middleware(RateLimit, per_minute=org.settings.rate_limit_per_minute)
    app.add_middleware(
        BodySizeLimit,
        max_bytes=org.settings.max_request_bytes,
        path_limits={"/blobs": org.settings.max_blob_bytes} if org.blobs is not None else None,
    )
    if org.settings.cors_origins:  # off by default
        app.add_middleware(
            CORSMiddleware,
            allow_origins=org.settings.cors_origins,
            allow_methods=["GET", "POST"],
            allow_headers=["Authorization", "Content-Type", IDEMPOTENCY_KEY_HEADER, "Last-Event-ID", "traceparent"],
        )
    if org.settings.admin_ui:
        from tgzr.orgs.org.ui.admin import mount

        mount(app, org)
    return app

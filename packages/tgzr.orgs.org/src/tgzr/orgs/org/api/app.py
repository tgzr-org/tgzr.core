"""HTTP and WebSocket API (spec: HTTP API, Realtime).

Routes for commands and queries are generated per module declaration with
their real payload/params models, so the OpenAPI document is exact and the
client SDK can be generated from it.
"""

import inspect
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, ValidationError
from tgzr.orgs.eventstore import AggregateNotFound, ConcurrencyError, StoredEvent, SubjectErased
from tgzr.orgs.org import __version__
from tgzr.orgs.org.api.middleware import BodySizeLimit, RateLimit
from tgzr.orgs.org.api.ws import add_subscribe_route
from tgzr.orgs.org.auth import (
    PERM_BLOBS_READ,
    PERM_BLOBS_WRITE,
    PERM_EVENTS_READ,
    PERM_SUBJECTS_ERASE,
    PERM_TOKENS_ADMIN,
    AuthError,
    Forbidden,
    Principal,
)
from tgzr.orgs.org.blobs import BlobRef, BlobTooLarge
from tgzr.orgs.org.builtin.module_changes import PERM_MODULES_ADMIN
from tgzr.orgs.org.bus import ProjectionLagging, UnknownCommand, UnknownPage, UnknownQuery
from tgzr.orgs.org.module_ops import ModuleOps, supervisor_pid
from tgzr.orgs.org.modules.api import CommandRejected, CommandSpec, PageSpec, QuerySpec
from tgzr.orgs.org.modules.catalog import UpdateChecker
from tgzr.orgs.org.modules.context import OwnershipError
from tgzr.orgs.org.org import Org
from tgzr.orgs.org.tokens import TokenError, UnknownToken


class CommandResponse(BaseModel):
    aggregate_id: str
    position: int


class ErasureResponse(BaseModel):
    subject_id: str
    key_existed: bool
    rebuilt: list[str]


class ApiTokenInfo(BaseModel):
    id: str
    name: str
    roles: list[str]
    created_at: datetime
    created_by: str
    expires_at: datetime | None
    revoked_at: datetime | None
    status: Literal["active", "revoked", "expired"]


class ApiTokenCreated(ApiTokenInfo):
    token: str  # the plaintext token: returned once, never stored


class CreateApiToken(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    roles: list[str] = Field(min_length=1)
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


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
    issuer: str
    subject: str
    app: str
    roles: list[str]
    permissions: list[str]


class AggregateDetail(BaseModel):
    type: str
    read_permission: str
    event_types: list[str]
    allowed: bool  # the caller may read it, so /subscribe delivers its events


class CommandDetail(BaseModel):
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


class InfoResponse(BaseModel):
    org: str
    version: str
    module_api: str
    organization: str
    modules: list[ModuleInfo]
    auth: AuthInfo


_bearer = HTTPBearer(auto_error=False)


def _error_handlers(app: FastAPI) -> None:
    def h(code: int, headers: dict | None = None) -> Callable:
        async def handler(_req: Request, exc: Exception) -> JSONResponse:
            return JSONResponse({"detail": str(exc) or exc.__class__.__name__}, status_code=code, headers=headers)

        return handler

    app.add_exception_handler(AuthError, h(401, {"WWW-Authenticate": "Bearer"}))
    app.add_exception_handler(Forbidden, h(403))
    app.add_exception_handler(OwnershipError, h(403))
    app.add_exception_handler(UnknownCommand, h(404))
    app.add_exception_handler(UnknownQuery, h(404))
    app.add_exception_handler(UnknownPage, h(404))
    app.add_exception_handler(AggregateNotFound, h(404))
    app.add_exception_handler(ConcurrencyError, h(409))
    app.add_exception_handler(SubjectErased, h(409))
    app.add_exception_handler(CommandRejected, h(400))
    app.add_exception_handler(ProjectionLagging, h(503, {"Retry-After": "1"}))
    app.add_exception_handler(ValidationError, h(422))
    app.add_exception_handler(TokenError, h(422))
    app.add_exception_handler(UnknownToken, h(404))


def create_app(org: Org, *, manage_lifecycle: bool = True) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if manage_lifecycle:
            org.start()
        try:
            yield
        finally:
            # Signal the broadcaster first so it winds down while the org's
            # followers stop; it is joined before the org can close the store.
            _app.state.broadcaster.request_stop()
            try:
                if manage_lifecycle:
                    org.stop()
            finally:
                _app.state.broadcaster.join()

    app = FastAPI(
        title=f"tgzr.orgs.org ({org.settings.name})",
        version=__version__,
        lifespan=lifespan,
        description="Org API. All routes except /health and /info need a bearer token: an OIDC access token or an org API token.",
    )
    app.state.org = org
    _error_handlers(app)

    def principal(
        creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    ) -> Principal:
        # Sync dependency: runs in the threadpool (JWKS fetch may do I/O).
        if creds is None or creds.scheme.lower() != "bearer":
            raise AuthError("missing bearer token")
        return org.authenticator.authenticate(creds.credentials)

    Auth = Annotated[Principal, Depends(principal)]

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
    def me(p: Auth) -> dict[str, Any]:
        """Who the token belongs to, and what the org's roles grant them."""
        return {
            "issuer": p.issuer,
            "subject": p.subject,
            "app": p.app,
            "roles": sorted(p.roles),
            "permissions": sorted(p.permissions),
        }

    def _detail(p: Principal, namespace: str) -> dict[str, Any]:
        lm = org.registry.modules.get(namespace)
        if lm is None:
            raise HTTPException(404, f"unknown module {namespace!r}")
        d = lm.module.describe()
        for item in d["commands"] + d["queries"] + d["pages"]:
            item["allowed"] = p.allows(item["permission"])
        for agg in d["aggregates"]:
            agg["allowed"] = p.allows(agg["read_permission"]) or p.allows(PERM_EVENTS_READ)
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
        after: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    ) -> list[StoredEvent]:
        """Read the log. Privileged: requires ``org:events:read``."""
        p.require(PERM_EVENTS_READ)
        return list(org.store.read(after=after, limit=limit))

    @app.post(
        "/admin/subjects/{subject_id}/erase", tags=["org"], response_model=ErasureResponse, operation_id="erase_subject"
    )
    def erase_subject(subject_id: str, p: Auth) -> dict[str, Any]:
        """Crypto-shred a person's personal data. Requires ``org:subjects:erase``."""
        p.require(PERM_SUBJECTS_ERASE)
        return org.erase_subject(subject_id)

    # -- org API tokens (D40) ---------------------------------------------------

    @app.get("/admin/tokens", tags=["org"], response_model=list[ApiTokenInfo], operation_id="list_api_tokens")
    def list_api_tokens(p: Auth) -> list[dict[str, Any]]:
        """Org API tokens (never their secrets). Requires ``org:tokens:admin``."""
        p.require(PERM_TOKENS_ADMIN)
        return [t.as_dict() for t in org.tokens.list()]

    @app.post(
        "/admin/tokens",
        tags=["org"],
        response_model=ApiTokenCreated,
        status_code=201,
        operation_id="create_api_token",
    )
    def create_api_token(body: CreateApiToken, p: Auth) -> dict[str, Any]:
        """Create a token; the response is the only time its plaintext is shown.
        Requires ``org:tokens:admin``; you may grant only roles whose
        permissions you hold; API tokens cannot create tokens."""
        tok, plaintext = org.tokens.create(
            body.name,
            body.roles,
            created_by=p.actor,
            expires_in=timedelta(days=body.expires_in_days) if body.expires_in_days else None,
            grantor=p,
        )
        return tok.as_dict() | {"token": plaintext}

    @app.delete("/admin/tokens/{token_id}", tags=["org"], status_code=204, operation_id="revoke_api_token")
    def revoke_api_token(token_id: str, p: Auth) -> None:
        """Revoke a token (idempotent). Requires ``org:tokens:admin``."""
        p.require(PERM_TOKENS_ADMIN)
        org.tokens.revoke(token_id)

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
        ``POST /aggregates/org.ModuleChange/commands/request``. Requires ``org:modules:admin``."""
        p.require(PERM_MODULES_ADMIN)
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
        p.require(PERM_MODULES_ADMIN)
        return [u.as_dict() for u in updates.check(org.registry, refresh=refresh)]

    # -- optional blob store ----------------------------------------------------

    if org.blobs is not None:

        @app.post("/blobs", tags=["org"], response_model=BlobRef, status_code=201, operation_id="put_blob")
        async def put_blob(request: Request, p: Auth) -> BlobRef:
            """Upload raw bytes (any Content-Type); returns the content address to
            reference from events. Requires ``org:blobs:write``."""
            p.require(PERM_BLOBS_WRITE)
            writer = org.blobs.begin()
            try:
                async for chunk in request.stream():
                    writer.write(chunk)
            except BlobTooLarge as e:
                raise HTTPException(413, str(e)) from e
            except BaseException:
                writer.abort()
                raise
            return writer.commit(request.headers.get("content-type", "application/octet-stream"))

        @app.get("/blobs/{sha256}", tags=["org"], operation_id="get_blob", response_class=StreamingResponse)
        def get_blob(sha256: str, p: Auth) -> StreamingResponse:
            """Download a blob by its SHA-256. Requires ``org:blobs:read``."""
            p.require(PERM_BLOBS_READ)
            found = org.blobs.open(sha256)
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
                },
            )

    # -- module commands and queries ---------------------------------------

    for spec in org.registry.commands.values():
        _add_command_route(app, org, spec, principal)
    for spec in org.registry.queries.values():
        _add_query_route(app, org, spec, principal)
    for page in org.registry.pages.values():
        _add_page_route(app, org, page, principal)

    add_subscribe_route(app, org)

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
            allow_headers=["Authorization", "Content-Type"],
        )
    if org.settings.admin_ui:
        from tgzr.orgs.org.ui.admin import mount

        mount(app, org)
    return app


def _op_id(*parts: str) -> str:
    return "_".join(p.replace(".", "_") for p in parts)


def _add_command_route(app: FastAPI, org: Org, spec: CommandSpec, principal_dep: Callable) -> None:
    model = spec.payload_model
    tags = [spec.module]
    summary = f"{spec.aggregate_type}: {spec.name}"
    description = (spec.description + "\n\n" if spec.description else "") + f"Requires `{spec.permission}`."

    if spec.creates:

        def endpoint(payload: Any, p: Principal) -> CommandResponse:
            r = org.commands.execute(p, spec.aggregate_type, spec.name, payload)
            return CommandResponse(aggregate_id=r.aggregate_id, position=r.position)

        params = [
            inspect.Parameter("payload", inspect.Parameter.KEYWORD_ONLY, annotation=model),
            inspect.Parameter(
                "p", inspect.Parameter.KEYWORD_ONLY, annotation=Annotated[Principal, Depends(principal_dep)]
            ),
        ]
        code = status.HTTP_201_CREATED
    else:

        def endpoint(aggregate_id: str, payload: Any, p: Principal) -> CommandResponse:  # type: ignore[misc]
            r = org.commands.execute(p, spec.aggregate_type, spec.name, payload, aggregate_id)
            return CommandResponse(aggregate_id=r.aggregate_id, position=r.position)

        params = [
            inspect.Parameter("aggregate_id", inspect.Parameter.KEYWORD_ONLY, annotation=str),
            inspect.Parameter("payload", inspect.Parameter.KEYWORD_ONLY, annotation=model),
            inspect.Parameter(
                "p", inspect.Parameter.KEYWORD_ONLY, annotation=Annotated[Principal, Depends(principal_dep)]
            ),
        ]
        code = status.HTTP_200_OK

    endpoint.__signature__ = inspect.Signature(params, return_annotation=CommandResponse)  # type: ignore[attr-defined]
    endpoint.__name__ = _op_id("command", spec.aggregate_type, spec.name)
    app.add_api_route(
        spec.path,
        endpoint,
        methods=["POST"],
        response_model=CommandResponse,
        status_code=code,
        tags=tags,
        summary=summary,
        description=description,
        operation_id=_op_id(spec.aggregate_type, spec.name),
    )


def _add_query_route(app: FastAPI, org: Org, spec: QuerySpec, principal_dep: Callable) -> None:
    model = spec.params_model

    def endpoint(params: Any, p: Principal, min_position: int | None = None) -> Any:
        return org.queries.run(p, spec.module, spec.name, params, min_position)

    sig_params = [
        inspect.Parameter("params", inspect.Parameter.KEYWORD_ONLY, annotation=Annotated[model, Query()]),
        inspect.Parameter("p", inspect.Parameter.KEYWORD_ONLY, annotation=Annotated[Principal, Depends(principal_dep)]),
        inspect.Parameter(
            "min_position",
            inspect.Parameter.KEYWORD_ONLY,
            annotation=Annotated[
                int | None, Query(ge=0, description="Wait until projections reach this position (read-your-writes)")
            ],
            default=None,
        ),
    ]
    endpoint.__signature__ = inspect.Signature(sig_params)  # type: ignore[attr-defined]
    endpoint.__name__ = _op_id("query", spec.module, spec.name)
    response_model = spec.response_type if spec.response_type is not Any else None
    app.add_api_route(
        spec.path,
        endpoint,
        methods=["GET"],
        response_model=response_model,
        tags=[spec.module],
        summary=f"{spec.module}: {spec.name}",
        description=(spec.description + "\n\n" if spec.description else "") + f"Requires `{spec.permission}`.",
        operation_id=_op_id(spec.module, "query", spec.name),
    )


def _add_page_route(app: FastAPI, org: Org, spec: PageSpec, principal_dep: Callable) -> None:
    def endpoint(p: Annotated[Principal, Depends(principal_dep)]) -> dict[str, Any]:
        return org.pages.render(p, spec.module, spec.name)

    endpoint.__name__ = _op_id("page", spec.module, spec.name)
    app.add_api_route(
        spec.path,
        endpoint,
        methods=["GET"],
        tags=[spec.module],
        summary=f"{spec.module}: {spec.name} page",
        description=(spec.description + "\n\n" if spec.description else "")
        + f"A remote_ui document (tgzr.libs.nice). Requires `{spec.permission}`.",
        operation_id=_op_id(spec.module, "page", spec.name),
    )

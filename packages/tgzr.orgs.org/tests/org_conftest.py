"""Every test runs on SQLite and PostgreSQL (spec: Testing requirements).

PostgreSQL: ``TGZR_TEST_PG_URL`` or the ``TGZR_TEST_PG_*`` variables when
set; otherwise one local server per test session from the ``pgserver`` package
(a dev dependency). Each test gets its own schema, dropped afterwards. Without
any server the postgres variants are skipped, unless TGZR_REQUIRE_PG=1 (``tgzr.tools.devops ci test``),
in which case they fail.
"""

from __future__ import annotations

import os
import re
import tempfile
import uuid
from collections.abc import Iterator

import psycopg
import pytest
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.tasks.server
from fastapi.testclient import TestClient
from org_testing import TestStore
from sqlalchemy.engine import make_url
from tgzr.orgs.eventstore import AppendContext, create_tables
from tgzr.orgs.eventstore.crypto import generate_master_key
from tgzr.orgs.org.api.app import create_app
from tgzr.orgs.org.db import StoreConfig, make_engine
from tgzr.orgs.org.org import Org
from tgzr.orgs.org.settings import OrgSettings


def _pg_from_env() -> dict | None:
    url = os.environ.get("TGZR_TEST_PG_URL")
    if url:
        u = make_url(url)
        return dict(
            host=u.host or "127.0.0.1",
            port=u.port or 5432,
            user=u.username or "postgres",
            password=u.password or "",
            dbname=u.database or "postgres",
        )
    if os.environ.get("TGZR_TEST_PG_HOST"):
        return dict(
            host=os.environ["TGZR_TEST_PG_HOST"],
            port=int(os.environ.get("TGZR_TEST_PG_PORT", "5432")),
            user=os.environ.get("TGZR_TEST_PG_USER", "tgzr"),
            password=os.environ.get("TGZR_TEST_PG_PASSWORD", "tgzr"),
            dbname=os.environ.get("TGZR_TEST_PG_DBNAME", "tgzr_test"),
        )
    return None


@pytest.fixture(scope="session")
def pg_params() -> Iterator[dict]:
    """Connection parameters of the test PostgreSQL server."""
    params = _pg_from_env()
    if params is not None:
        yield params
        return
    try:
        import pgserver
    except ImportError as e:
        if os.environ.get("TGZR_REQUIRE_PG") == "1":
            raise
        pytest.skip(f"no PostgreSQL for tests: {e}")
    data = tempfile.mkdtemp(prefix="tgzr-org-pg-")
    srv = pgserver.get_server(data, cleanup_mode="stop")
    u = make_url(srv.get_uri())
    host = u.host or u.query.get("host") or "127.0.0.1"
    yield dict(
        host=host,
        port=u.port or 5432,
        user=u.username or "postgres",
        password=u.password or "",
        dbname=u.database or "postgres",
    )
    srv.cleanup()


def pg_connect(params: dict, **kw) -> psycopg.Connection:
    return psycopg.connect(**params, autocommit=True, connect_timeout=3, **kw)


def _pg_config(params: dict, schema: str) -> StoreConfig:
    return StoreConfig(
        backend="postgres",
        pg_host=params["host"],
        pg_port=params["port"],
        pg_user=params["user"],
        pg_password=params["password"],
        pg_dbname=params["dbname"],
        pg_schema=schema,
    )


@pytest.fixture
def pg_schema(pg_params) -> Iterator[str]:
    try:
        admin = pg_connect(pg_params)
    except psycopg.OperationalError as e:
        if os.environ.get("TGZR_REQUIRE_PG") == "1":
            raise
        pytest.skip(f"PostgreSQL not reachable: {e}")
    schema = f"t_{uuid.uuid4().hex[:12]}"
    admin.execute(f'CREATE SCHEMA "{schema}"')
    try:
        yield schema
    finally:
        admin.execute(f'DROP SCHEMA "{schema}" CASCADE')
        admin.close()


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
def config(request, tmp_path) -> StoreConfig:
    if request.param == "sqlite":
        return StoreConfig(backend="sqlite", sqlite_path=str(tmp_path / "org.sqlite"))
    return _pg_config(request.getfixturevalue("pg_params"), request.getfixturevalue("pg_schema"))


@pytest.fixture
def pg_config(pg_params, pg_schema) -> StoreConfig:
    return _pg_config(pg_params, pg_schema)


@pytest.fixture
def engine(config):
    e = make_engine(config)
    create_tables(e)
    yield e
    e.dispose()


@pytest.fixture
def store(engine) -> Iterator[TestStore]:
    s = TestStore(engine)
    yield s
    s.close()


@pytest.fixture
def ctx() -> AppendContext:
    return AppendContext(actor="oidc:https://id.example|alice", module="spike")


# ---------------------------------------------------------------------------
# Org-level fixtures: a full org with the two first-party modules, a test
# OIDC issuer (RSA keys + JWKS) and token minting.
# ---------------------------------------------------------------------------

import time as _time

import jwt as _jwt
from cryptography.hazmat.primitives.asymmetric import rsa as _rsa

ISSUER = "https://issuer.test"
AUDIENCE = "tgzr.orgs.org"
# Scopes do not grant anything (D37); tokens carry the identity scopes only.
DEFAULT_SCOPE = "openid offline_access"


class FakeIssuer:
    """Signs tokens like an OIDC provider; supports key rotation."""

    def __init__(self) -> None:
        self.keys: dict[str, _rsa.RSAPrivateKey] = {}
        self.current = ""
        self.jwks_fetches = 0
        self.rotate()

    def rotate(self) -> str:
        kid = f"k{len(self.keys) + 1}"
        self.keys[kid] = _rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.current = kid
        return kid

    def jwks(self) -> dict:
        self.jwks_fetches += 1
        out = []
        for kid, k in self.keys.items():
            jwk = _jwt.algorithms.RSAAlgorithm.to_jwk(k.public_key(), as_dict=True)
            jwk.update(kid=kid, use="sig", alg="RS256")
            out.append(jwk)
        return {"keys": out}

    def token(
        self,
        sub: str = "alice",
        scope: str | None = DEFAULT_SCOPE,
        *,
        iss: str = ISSUER,
        aud: str = AUDIENCE,
        exp_in: int = 300,
        nbf_in: int | None = None,
        azp: str = "desktop-app",
        kid: str | None = None,
        key: _rsa.RSAPrivateKey | None = None,
        extra: dict | None = None,
    ) -> str:
        """Carries ``email`` = ``<sub>@test.example`` and ``email_verified``
        (override or drop them with ``extra``, a None value drops a claim)."""
        now = int(_time.time())
        claims = {
            "iss": iss,
            "aud": aud,
            "sub": sub,
            "iat": now,
            "exp": now + exp_in,
            "azp": azp,
            "email": f"{sub}@test.example",
            "email_verified": True,
        }
        if scope is not None:
            claims["scope"] = scope
        if nbf_in is not None:
            claims["nbf"] = now + nbf_in
        claims.update(extra or {})
        claims = {k: v for k, v in claims.items() if v is not None or k == "sub"}
        kid = kid or self.current
        return _jwt.encode(claims, key or self.keys[kid], algorithm="RS256", headers={"kid": kid})


@pytest.fixture
def issuer() -> FakeIssuer:
    return FakeIssuer()


def make_org_settings(config: StoreConfig, tmp_path, **overrides):
    base = dict(
        name="acme",
        db_backend=config.backend,
        sqlite_path=config.sqlite_path,
        pg_host=config.pg_host,
        pg_port=config.pg_port,
        pg_user=config.pg_user,
        pg_password=config.pg_password,
        pg_dbname=config.pg_dbname,
        pg_schema=config.pg_schema,
        oidc_issuer=ISSUER,
        oidc_audience=AUDIENCE,
        master_key=generate_master_key(),
        rate_limit_per_minute=0,
        project_dir=tmp_path,
        allow_local_modules=True,
        read_your_writes_timeout=5.0,
    )
    base.update(overrides)
    return OrgSettings(_env_file=None, **base)  # type: ignore[call-arg]


@pytest.fixture
def org_settings(config, tmp_path):
    return make_org_settings(config, tmp_path)


@pytest.fixture
def first_party_modules():
    return [tgzr.orgs.modules.directory.server.module, tgzr.orgs.modules.tasks.server.module]


@pytest.fixture
def org(org_settings, issuer, first_party_modules):
    """Migrated org with the default access seed, whose member 'alice' is admin (in the group
    'admins'; the default token's subject)."""
    n = Org(org_settings, modules=first_party_modules, jwks_fetch=issuer.jwks)
    n.migrate()
    n.seed_access()
    add_member(n, "alice", "admin")
    n.catch_up()  # the directory registers alice as a person (D52), before the test starts
    yield n
    n.close()


@pytest.fixture
def client(org):
    with TestClient(create_app(org)) as c:
        yield c


def add_member(org: Org, sub: str, *groups: str, email: str | None = None, iss: str = ISSUER) -> str:
    """Invite and activate a member (D52) for tokens of ``sub``, in ``groups`` ("admin" means
    the group ``admins``, which the default seed makes org admins), and wait until
    authentication and the access index see it. Returns the member id."""
    from tgzr.orgs.org.auth import system_principal
    from tgzr.orgs.org.members import MEMBERS_ACTOR

    email = email or f"{sub}@test.example"
    names = ["admins" if g == "admin" else g for g in groups]
    if "admins" in names:
        grant(org, "org:self#admin@group:admins#member")  # the default seed's tuple (idempotent)
    mid = org.commands.execute(
        system_principal("test"), "org.Member", "invite", {"email": email, "groups": names}
    ).aggregate_id
    org.commands.execute(
        system_principal(MEMBERS_ACTOR),
        "org.Member",
        "activate",
        {"issuer": iss, "subject": sub, "name": sub, "email": email},
        mid,
    )
    for g in names:  # what Membership writes at a real first sign-in
        grant(org, f"group:{g}#member@user:{iss}|{sub}")
    sync_members(org)
    sync_access(org)
    return mid


def grant(org: Org, text: str) -> int:
    """Write a tuple ``object#relation@subject`` as the org (idempotent); returns its position."""
    from tgzr.orgs.org.access.tuples import parse_tuple
    from tgzr.orgs.org.auth import system_principal

    return org.commands.execute(system_principal("test"), "access.Tuple", "grant", parse_tuple(text).data()).position


def sync_access(org: Org, pos: int | None = None) -> None:
    """Let the access closure (the entities tree projection) reach ``pos`` (default: the head)."""
    pos = org.store.max_position() if pos is None else pos
    runner = org.projections.get("entities.tree")
    if org.followers.running:
        assert runner.wait_for(pos, 5.0)
    else:
        runner.catch_up()


def member_token(org: Org, issuer: FakeIssuer, sub: str, *groups: str, **kw) -> str:
    """A token for ``sub``, made a member in ``groups`` first if it is not one yet."""
    if org.member_book.by_identity(ISSUER, sub) is None:
        add_member(org, sub, *groups)
    return issuer.token(sub=sub, **kw)


def sync_members(org: Org, pos: int | None = None) -> None:
    """Let the members projection reach ``pos`` (default: the head) and reload the book."""
    pos = org.store.max_position() if pos is None else pos
    runner = org.projections.get("org.members")
    if org.followers.running:
        assert runner.wait_for(pos, 5.0)
    else:
        runner.catch_up()
    # A look already running in another thread (on_advance, TTL) makes refresh() a no-op: retry
    # until the book has seen what the projection applied.
    for _ in range(250):
        org.member_book.refresh()
        if org.member_book.position == org.store.follower_position("org.members"):
            return
        _time.sleep(0.02)
    raise AssertionError(f"member book stuck before position {pos}")


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# -- an OIDC provider and transport for tgzr.orgs.connect tests (from V2 test_sdk) --

import base64  # noqa: E402
import hashlib  # noqa: E402
import secrets  # noqa: E402
import threading  # noqa: E402
import urllib.parse  # noqa: E402

import httpx  # noqa: E402


class FakeProvider:
    """OIDC authorization server: discovery, authorize (via the 'browser'),
    token endpoint with PKCE verification and refresh."""

    def __init__(self, issuer):
        self.issuer = issuer
        self.codes: dict[str, dict] = {}
        self.refresh: dict[str, str] = {}
        self.tamper_state = False

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": ISSUER,
                    "authorization_endpoint": f"{ISSUER}/authorize",
                    "token_endpoint": f"{ISSUER}/token",
                    "jwks_uri": f"{ISSUER}/jwks",
                },
            )
        if path == "/token":
            form = dict(urllib.parse.parse_qsl(request.content.decode()))
            if form["grant_type"] == "authorization_code":
                grant = self.codes.pop(form["code"], None)
                if grant is None or grant["redirect_uri"] != form["redirect_uri"]:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                digest = hashlib.sha256(form["code_verifier"].encode()).digest()
                if base64.urlsafe_b64encode(digest).rstrip(b"=").decode() != grant["challenge"]:
                    return httpx.Response(400, json={"error": "invalid_grant", "error_description": "PKCE"})
                scope = grant["scope"]
            elif form["grant_type"] == "refresh_token":
                scope = self.refresh.get(form["refresh_token"])
                if scope is None:
                    return httpx.Response(400, json={"error": "invalid_grant"})
            else:
                return httpx.Response(400, json={"error": "unsupported_grant_type"})
            rt = secrets.token_urlsafe(16)
            self.refresh[rt] = scope
            token = self.issuer.token(scope=scope, azp=form["client_id"])
            return httpx.Response(
                200, json={"access_token": token, "expires_in": 300, "refresh_token": rt, "scope": scope}
            )
        return httpx.Response(404)

    def browser(self, url: str) -> None:
        """What the user's browser + the provider's login page would do."""
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))
        assert q["response_type"] == "code" and q["code_challenge_method"] == "S256"
        assert q["redirect_uri"].startswith("http://127.0.0.1:")  # RFC 8252 loopback
        assert q["audience"] == AUDIENCE
        code = secrets.token_urlsafe(16)
        self.codes[code] = {"challenge": q["code_challenge"], "redirect_uri": q["redirect_uri"], "scope": q["scope"]}
        state = "forged" if self.tamper_state else q["state"]
        threading.Thread(
            target=httpx.get, args=(f"{q['redirect_uri']}?{urllib.parse.urlencode({'code': code, 'state': state})}",)
        ).start()


class RoutingTransport(httpx.BaseTransport):
    def __init__(self, provider: FakeProvider):
        self.provider = provider
        self.real = httpx.HTTPTransport()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "issuer.test":
            return self.provider.handle(request)
        return self.real.handle_request(request)


# -- module discovery sees the first-party modules the suite is written for ----------

_SUITE_MODULE_DISTS = {"tgzr.orgs.modules.directory", "tgzr.orgs.modules.tasks"}


@pytest.fixture(autouse=True)
def only_suite_modules(monkeypatch):
    """The workspace venv installs every module of tgzr.core (community too); an
    org project would only have what it installs. Discovery in these tests sees
    directory and tasks, as the V2 suite expects."""
    import tgzr.orgs.org.modules.loader as loader

    real = loader.entry_points

    def entry_points(**kw):
        eps = real(**kw)
        if kw.get("group") == loader.ENTRY_POINT_GROUP:
            return [ep for ep in eps if ep.dist is None or ep.dist.name in _SUITE_MODULE_DISTS]
        return eps

    monkeypatch.setattr(loader, "entry_points", entry_points)


# -- commands through the envelope (api.md) ----------------------------------------------


def command(
    client,
    name: str,
    payload: dict | None = None,
    aggregate_id: str | None = None,
    *,
    headers: dict | None = None,
    key: str | None = None,
    expected_version: int | None = None,
):
    """``POST /commands`` with the envelope; ``key`` is the Idempotency-Key."""
    h = dict(headers or {})
    if key:
        h["Idempotency-Key"] = key
    body = {"command": name, "payload": payload or {}}
    if aggregate_id is not None:
        body["aggregate_id"] = aggregate_id
    if expected_version is not None:
        body["expected_version"] = expected_version
    return client.post("/commands", json=body, headers=h)


def post_path(client, path: str, json: dict | None = None, headers: dict | None = None, **kw):
    """Run a command given in the compact V2 notation ``/aggregates/<type>[/<id>]/commands/<name>``:
    sends the V3 ``POST /commands`` envelope (api.md). Tests written for V2 keep their shape."""
    m = re.fullmatch(r"/aggregates/([^/]+)/(?:([^/]+)/)?commands/([^/]+)", path)
    assert m, f"not a command path: {path}"
    agg, aggregate_id, name = m.groups()
    return command(client, f"{agg}.{name}", json, aggregate_id, headers=headers, **kw)


# -- a live org on a free port (uvicorn in a thread) ------------------------------------------


def free_port() -> int:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def live_org(org):
    import uvicorn

    port = free_port()
    server = uvicorn.Server(uvicorn.Config(create_app(org), host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    deadline = _time.monotonic() + 10
    while not server.started and _time.monotonic() < deadline:
        _time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    t.join(timeout=10)


def service_client_id(name: str) -> str:
    """The client id :func:`add_service` gives the service ``name``."""
    return f"tgzr-svc-{name}"


def add_service(org: Org, name: str, *relations: str) -> str:
    """Register a service principal (V3-D12, V3-D55) with the client id
    ``tgzr-svc-<name>``, grant it ``relations`` on ``org:self`` ("admin",
    "reactor", "storage:manager"...), and wait until authentication sees it.
    Authenticate as it with :func:`service_token`."""
    from tgzr.orgs.org.auth import system_principal
    from tgzr.orgs.org.service_tokens import ORG_ISSUER

    client_id = service_client_id(name)
    res = org.commands.execute(
        system_principal("test"), "org.Service", "register", {"name": name, "client_id": client_id}
    )
    for rel in relations:
        grant(org, f"org:self#{rel}@service:{client_id}")
    sync_access(org)
    runner = org.projections.get("org.services")
    if org.followers.running:
        assert runner.wait_for(res.position, 5.0)
    else:
        runner.catch_up()
    for _ in range(250):
        org.service_book.refresh()
        if org.service_book.by_identity(ORG_ISSUER, client_id) is not None:
            return res.aggregate_id
        _time.sleep(0.02)
    raise AssertionError("service book did not load the service")


def service_token(org: Org, service_id: str) -> str:
    """An org-signed service token (V3-D55) for the service ``service_id``."""
    return org.service_tokens.issue(service_id)[0]


# -- tasks are entities with a tasks.Assignment extension (V3-D15) ------------------------------


def new_project(org, code: str = "P") -> str:
    from tgzr.orgs.org.auth import system_principal

    org.seed_entity_types()
    return org.commands.execute(
        system_principal("test"), "entities.Entity", "create", {"type": "project", "code": code}
    ).aggregate_id


def new_task(org, code: str, project: str, assignee: str | None = None) -> str:
    """A task entity under ``project``, assigned to ``assignee`` (a directory person id)."""
    from tgzr.orgs.org.auth import system_principal

    a = system_principal("test")
    tid = org.commands.execute(
        a, "entities.Entity", "create", {"type": "task", "code": code, "parent_id": project}
    ).aggregate_id
    if assignee is not None:
        org.commands.execute(a, "tasks.Assignment", "assign", {"person_id": assignee}, tid)
    return tid

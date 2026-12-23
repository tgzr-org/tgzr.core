"""Milestone 2: core org: migrations, HTTP commands/queries, read-your-writes,
log endpoint, rebuild, OpenAPI."""

from __future__ import annotations

import pytest
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.tasks.server
from org_conftest import bearer, member_token, new_project, new_task, post_path
from sqlalchemy import inspect, select
from tgzr.orgs.modules.tasks.server import assignments, task_people
from tgzr.orgs.org import migrations
from tgzr.orgs.org.org import Org, OrgError


def register(client, token, name="Ada", email="ada@example.com"):
    r = post_path(
        client,
        "/aggregates/directory.Person/commands/register",
        json={"name": name, "email": email},
        headers=bearer(token),
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_health_and_info_are_public(client):
    assert client.get("/health").json()["status"] == "ok"
    info = client.get("/info").json()
    assert info["module_api"] == "3.0" and info["client_api"] == "4.0"
    assert {m["namespace"]: m["version"] for m in info["modules"]} == {
        "directory": tgzr.orgs.modules.directory.__version__,
        "org": "1.1.0",  # built in (D46; members D52)
        "edge_requirements": "1.0.0",  # built in (D48)
        "user_documents": "1.0.0",  # built in (D62)
        "environments": "1.0.0",  # built in (V3-D18)
        "entities": "1.0.0",  # built in (V3-D15)
        "access": "1.0.0",  # built in (V3-D16)
        "links": "1.0.0",  # built in (V3-D25)
        "settings": "1.0.0",  # built in (V3-D49)
        "secrets": "1.0.0",  # built in (V3-D62)
        "terms": "1.0.0",  # built in (V3-D78)
        "avatar": "1.0.0",  # built in (V3-D81)
        "tasks": tgzr.orgs.modules.tasks.__version__,
    }
    assert info["auth"]["issuer"] == "https://issuer.test"


def test_command_then_query_with_read_your_writes(client, issuer):
    tok = issuer.token()
    created = register(client, tok)
    assert created["position"] > 0
    r = client.get("/queries/directory/people", params={"min_position": created["position"]}, headers=bearer(tok))
    assert r.status_code == 200, r.text
    assert [p["name"] for p in r.json()] == ["Ada", "alice"]  # alice: the admin member (D52)

    r = post_path(
        client,
        f"/aggregates/directory.Person/{created['aggregate_id']}/commands/rename",
        json={"name": "Ada L."},
        headers=bearer(tok),
    )
    assert r.status_code == 200 and r.json()["position"] > created["position"]
    rows = client.get(
        "/queries/directory/people", params={"min_position": r.json()["position"]}, headers=bearer(tok)
    ).json()
    assert rows[0]["name"] == "Ada L." and rows[0]["version"] == 2


def test_error_mapping(client, issuer):
    tok = issuer.token()
    # unknown aggregate -> 404
    r = post_path(
        client,
        "/aggregates/directory.Person/00000000-0000-0000-0000-000000000000/commands/rename",
        json={"name": "x"},
        headers=bearer(tok),
    )
    assert r.status_code == 404
    # invalid payload -> 422
    r = post_path(
        client,
        "/aggregates/directory.Person/commands/register",
        json={"name": "", "email": "nope"},
        headers=bearer(tok),
    )
    assert r.status_code == 422
    # domain rule -> 400
    pid = register(client, tok)["aggregate_id"]
    post_path(client, f"/aggregates/directory.Person/{pid}/commands/archive", json={}, headers=bearer(tok))
    r = post_path(
        client, f"/aggregates/directory.Person/{pid}/commands/rename", json={"name": "y"}, headers=bearer(tok)
    )
    assert r.status_code == 400 and "archived" in r.json()["detail"]
    # unknown query -> 404
    assert client.get("/queries/directory/nope", headers=bearer(tok)).status_code == 404


def test_events_are_access_checked(client, issuer, org):
    admin = issuer.token()
    head = org.store.max_position()  # after the members' events
    register(client, admin)
    r = client.get("/events", params={"after": head, "limit": 10}, headers=bearer(admin))
    assert r.status_code == 200, r.text
    ev = r.json()[0]
    assert ev["event_type"] == "directory.Person.Registered"
    assert ev["actor"] == "https://issuer.test|alice" and ev["app"] == "desktop-app"
    # A member reads the events whose read permission is bound to a relation they hold
    # (directory:read: every org member), nothing else.
    taskonly = member_token(org, issuer, "bob", "tasks_reader")
    # org:self#member@* (seeded at start) must be in the access closure first: it is
    # kept by the entities tree projection, which runs in the background here.
    assert org.projections.get("entities.tree").wait_for(org.store.max_position(), 5.0)
    types = {e["stream_type"] for e in client.get("/events", params={"limit": 1000}, headers=bearer(taskonly)).json()}
    assert "directory.Person" in types and "org.Member" not in types and "org.Role" not in types


def test_lagging_projection_returns_503(client, issuer, org):
    tok = issuer.token()
    org.settings.read_your_writes_timeout = 0.2
    org.queries.timeout = 0.2
    r = client.get("/queries/directory/people", params={"min_position": 10_000}, headers=bearer(tok))
    assert r.status_code == 503 and r.headers["retry-after"] == "1"


def test_migrations_tracked_per_module(org):
    insp = inspect(org.engine)
    tables = set(insp.get_table_names())
    assert {"alembic_version_core", "alembic_version_directory", "alembic_version_tasks"} <= tables
    assert {"directory_people", "tasks_assignments", "tasks_people", "followers", "events"} <= tables
    assert migrations.is_current(org.engine, "directory", org.registry.modules["directory"].module.migrations)
    assert org.pending_migrations() == []
    assert org.migrate() == []  # idempotent


def test_start_refuses_with_pending_migrations(org_settings, issuer, first_party_modules):
    n = Org(org_settings, modules=first_party_modules, jwks_fetch=issuer.jwks)
    try:
        assert "core" in n.pending_migrations()
        with pytest.raises(OrgError, match="Pending migrations"):
            n.start()
    finally:
        n.close()


def test_module_projection_rebuild_matches_incremental(client, issuer, org):
    tok = issuer.token()
    ids = [register(client, tok, f"P{i}", f"p{i}@x.io")["aggregate_id"] for i in range(4)]
    org.catch_up()  # tasks.board learns about the people
    project = new_project(org)
    for i in range(6):
        new_task(org, f"T{i}", project, assignee=ids[i % 4])
    org.catch_up()

    def dump():
        with org.engine.connect() as c:
            return (
                sorted(map(tuple, c.execute(select(assignments)))),
                sorted(map(tuple, c.execute(select(task_people)))),
            )

    before = dump()
    org.projections.get("tasks.board").rebuild()
    assert dump() == before


def test_openapi_is_generic_with_the_envelope_routes(client):
    """V3-D9: typed access comes from module contracts; OpenAPI is correct but generic."""
    spec = client.get("/openapi.json").json()
    paths = spec["paths"]
    assert {"/commands", "/queries", "/events", "/events/stream", "/schemas/{event_type}/v{version}"} <= set(paths)
    assert "/queries/{namespace}/{name}" in paths and "/pages/{namespace}/{name}" in paths
    assert not [p for p in paths if p.startswith("/aggregates/")]  # no per-command routes (D19 replaced)
    assert {"CommandEnvelope", "QueryEnvelope", "CommandResponse"} <= set(spec["components"]["schemas"])


def test_me_reflects_membership(client, org, issuer):
    assert client.get("/me").status_code == 401
    me = client.get("/me", headers=bearer(member_token(org, issuer, "bob", "reader"))).json()
    assert me["subject"] == "bob" and me["issuer"] == "https://issuer.test" and me["app"] == "desktop-app"
    assert me["groups"] == ["reader"] and me["relations"] == ["member"]
    # What the modules bind to org#member by default (every active member with the default seed).
    assert me["permissions"] == [
        "access:read",
        "avatar:read",
        "directory:read",
        "entities:read",
        "environments:read",
        "secrets:read",
        "settings:read",
        "tasks:read",
        "terms:read",
    ]


def test_modules_describe_declarations_and_caller_permissions(client, issuer, org):
    assert client.get("/modules").status_code == 401
    reader = bearer(member_token(org, issuer, "bob", "reader"))
    mods = {m["namespace"]: m for m in client.get("/modules", headers=reader).json()}
    assert set(mods) == {
        "access",
        "avatar",
        "directory",
        "edge_requirements",
        "entities",
        "environments",
        "links",
        "org",
        "secrets",
        "terms",
        "settings",
        "tasks",
        "user_documents",
    }
    assert mods["org"]["pages"] == [
        {
            "name": "members",
            "description": "Invite members (into groups), suspend or remove them. Group memberships change on\n    the Access page.",
            "permission": "org:members:admin",
            "method": "GET",
            "path": "/pages/org/members",
            "allowed": False,
        },
    ]
    d = mods["directory"]
    assert d["version"] == tgzr.orgs.modules.directory.__version__ and d["projections"]
    person = next(a for a in d["aggregates"] if a["type"] == "directory.Person")
    assert person["read_permission"] == "directory:read" and person["allowed"] is True
    assert person["event_types"] == [
        "directory.Person.Archived",
        "directory.Person.EmailChanged",
        "directory.Person.LinkedToMember",
        "directory.Person.Registered",
        "directory.Person.Renamed",
    ]  # not the never-emitted placeholder 'directory.Person.Created'
    task = next(a for a in mods["tasks"]["aggregates"] if a["type"] == "tasks.Assignment")
    assert "tasks.Assignment.Assigned" in task["event_types"]  # the entity extension (V3-D15)
    register_cmd = next(c for c in d["commands"] if c["name"] == "register")
    assert register_cmd["path"] == "/commands" and register_cmd["command"] == "directory.Person.register"
    assert register_cmd["creates"] and register_cmd["method"] == "POST"
    assert register_cmd["allowed"] is False  # readers cannot write
    assert set(register_cmd["payload_schema"]["required"]) == {"name", "email"}
    people = next(q for q in d["queries"] if q["name"] == "people")
    assert people["path"] == "/queries" and people["query"] == "directory.people" and people["allowed"] is True
    assert people["get_path"] == "/queries/directory/people"
    assert people["params_schema"]["properties"]["include_archived"]["type"] == "boolean"
    assert mods["tasks"]["requires"] == ["directory"] and mods["tasks"]["reactions"]

    admin = bearer(issuer.token())
    one = client.get("/modules/directory", headers=admin).json()
    assert all(c["allowed"] for c in one["commands"] + one["queries"])
    assert client.get("/modules/nope", headers=admin).status_code == 404
    eve = bearer(member_token(org, issuer, "eve", "tasks_reader"))
    eve_dir = client.get("/modules/directory", headers=eve).json()
    assert [a["allowed"] for a in eve_dir["aggregates"]] == [True]  # directory:read: every member
    assert not any(c["allowed"] for c in eve_dir["commands"])  # directory:write: editors and admins

    # Every advertised path is a real route.
    routes = set(client.get("/openapi.json").json()["paths"])
    for m in mods.values():
        for item in m["commands"] + m["queries"]:
            assert item["path"] in routes, item


def test_the_published_client_api_is_the_clients():
    """/info publishes the client API the org's apps are written against: the one
    tgzr.edge.nice_client provides (the 3.1 bump once left the org saying 3.0)."""
    plugins = pytest.importorskip("tgzr.edge.nice_client.plugins")
    from tgzr.orgs.org import CLIENT_API_VERSION

    assert CLIENT_API_VERSION == plugins.CLIENT_API_VERSION

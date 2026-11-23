"""Milestone 2: core org: migrations, HTTP commands/queries, read-your-writes,
log endpoint, rebuild, OpenAPI."""

from __future__ import annotations

import pytest
import tgzr.orgs.modules.directory
import tgzr.orgs.modules.tasks
from org_conftest import bearer, member_token
from sqlalchemy import inspect, select
from tgzr.orgs.modules.tasks import task_people, tasks_table
from tgzr.orgs.org import migrations
from tgzr.orgs.org.org import Org, OrgError


def register(client, token, name="Ada", email="ada@example.com"):
    r = client.post(
        "/aggregates/directory.Person/commands/register",
        json={"name": name, "email": email},
        headers=bearer(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_health_and_info_are_public(client):
    assert client.get("/health").json()["status"] == "ok"
    info = client.get("/info").json()
    assert info["module_api"] == "1.1"
    assert {m["namespace"]: m["version"] for m in info["modules"]} == {
        "directory": tgzr.orgs.modules.directory.__version__,
        "org": "1.1.0",  # built in (D46; members D52)
        "edge_requirements": "1.0.0",  # built in (D48)
        "user_documents": "1.0.0",  # built in (D62)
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

    r = client.post(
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
    r = client.post(
        "/aggregates/directory.Person/00000000-0000-0000-0000-000000000000/commands/rename",
        json={"name": "x"},
        headers=bearer(tok),
    )
    assert r.status_code == 404
    # invalid payload -> 422
    r = client.post(
        "/aggregates/directory.Person/commands/register", json={"name": "", "email": "nope"}, headers=bearer(tok)
    )
    assert r.status_code == 422
    # domain rule -> 400
    pid = register(client, tok)["aggregate_id"]
    client.post(f"/aggregates/directory.Person/{pid}/commands/archive", json={}, headers=bearer(tok))
    r = client.post(f"/aggregates/directory.Person/{pid}/commands/rename", json={"name": "y"}, headers=bearer(tok))
    assert r.status_code == 400 and "archived" in r.json()["detail"]
    # unknown query -> 404
    assert client.get("/queries/directory/nope", headers=bearer(tok)).status_code == 404


def test_events_endpoint_is_privileged(client, issuer, org):
    admin = issuer.token()
    head = org.store.max_position()  # after the members' events
    register(client, admin)
    r = client.get("/events", params={"after": head, "limit": 10}, headers=bearer(admin))
    assert r.status_code == 200, r.text
    ev = r.json()[0]
    assert ev["event_type"] == "directory.Person.Registered"
    assert ev["actor"] == "https://issuer.test|alice" and ev["app"] == "desktop-app"
    staff = member_token(org, issuer, "bob", "member")
    assert client.get("/events", headers=bearer(staff)).status_code == 403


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
    assert {"directory_people", "tasks_tasks", "tasks_people", "followers", "events"} <= tables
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
    for i in range(6):
        r = client.post(
            "/aggregates/tasks.Task/commands/create",
            json={"title": f"T{i}", "assignee_id": ids[i % 4]},
            headers=bearer(tok),
            params={},
        )
        # assignee must be visible to the tasks projection first: retry once caught up
        if r.status_code == 400:
            org.catch_up()
            r = client.post(
                "/aggregates/tasks.Task/commands/create",
                json={"title": f"T{i}", "assignee_id": ids[i % 4]},
                headers=bearer(tok),
            )
        assert r.status_code == 201, r.text
    org.catch_up()

    def dump():
        with org.engine.connect() as c:
            return (
                sorted(map(tuple, c.execute(select(tasks_table)))),
                sorted(map(tuple, c.execute(select(task_people)))),
            )

    before = dump()
    org.projections.get("tasks.board").rebuild()
    assert dump() == before


def test_openapi_has_typed_module_routes(client):
    spec = client.get("/openapi.json").json()
    paths = spec["paths"]
    assert "/aggregates/directory.Person/commands/register" in paths
    assert "/aggregates/tasks.Task/{aggregate_id}/commands/assign" in paths
    assert "/queries/tasks/board" in paths
    schemas = spec["components"]["schemas"]
    assert {"RegisterPerson", "CreateTask", "TaskRow", "PersonRow", "CommandResponse"} <= set(schemas)
    params = {p["name"] for p in paths["/queries/tasks/board"]["get"]["parameters"]}
    assert {"assignee_id", "include_done", "min_position"} <= params


def test_me_reflects_membership(client, org, issuer):
    assert client.get("/me").status_code == 401
    me = client.get("/me", headers=bearer(member_token(org, issuer, "bob", "reader"))).json()
    assert me["subject"] == "bob" and me["issuer"] == "https://issuer.test" and me["app"] == "desktop-app"
    assert me["roles"] == ["reader"]
    assert me["permissions"] == ["directory:read", "tasks:read"]


def test_modules_describe_declarations_and_caller_permissions(client, issuer, org):
    assert client.get("/modules").status_code == 401
    reader = bearer(member_token(org, issuer, "bob", "reader"))
    mods = {m["namespace"]: m for m in client.get("/modules", headers=reader).json()}
    assert set(mods) == {"directory", "edge_requirements", "org", "tasks", "user_documents"}
    assert mods["org"]["pages"] == [
        {
            "name": "admin",
            "description": "Manage org roles and the permissions they grant.",
            "permission": "org:roles:admin",
            "method": "GET",
            "path": "/pages/org/admin",
            "allowed": False,
        },
        {
            "name": "members",
            "description": "Invite members, change their roles, suspend or remove them.",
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
    task = next(a for a in mods["tasks"]["aggregates"] if a["type"] == "tasks.Task")
    assert "tasks.Task.Created" in task["event_types"]  # a real creation event
    register_cmd = next(c for c in d["commands"] if c["name"] == "register")
    assert register_cmd["path"] == "/aggregates/directory.Person/commands/register"
    assert register_cmd["creates"] and register_cmd["method"] == "POST"
    assert register_cmd["allowed"] is False  # readers cannot write
    assert set(register_cmd["payload_schema"]["required"]) == {"name", "email"}
    people = next(q for q in d["queries"] if q["name"] == "people")
    assert people["path"] == "/queries/directory/people" and people["allowed"] is True
    assert people["params_schema"]["properties"]["include_archived"]["type"] == "boolean"
    assert mods["tasks"]["requires"] == ["directory"] and mods["tasks"]["reactions"]

    admin = bearer(issuer.token())
    one = client.get("/modules/directory", headers=admin).json()
    assert all(c["allowed"] for c in one["commands"] + one["queries"])
    assert client.get("/modules/nope", headers=admin).status_code == 404
    nobody = bearer(member_token(org, issuer, "eve", "tasks_reader"))
    no_dir = client.get("/modules/directory", headers=nobody).json()
    assert [a["allowed"] for a in no_dir["aggregates"]] == [False]

    # Every advertised path is a real route.
    routes = set(client.get("/openapi.json").json()["paths"])
    for m in mods.values():
        for item in m["commands"] + m["queries"]:
            assert item["path"] in routes, item

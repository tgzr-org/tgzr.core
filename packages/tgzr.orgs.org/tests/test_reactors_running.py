"""Running reactors (headless-and-farm.md): declarations, heartbeats and health, exports."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from org_conftest import add_service, service_token
from tgzr.orgs.contract import NoParams
from tgzr.orgs.org.api.app import create_app
from tgzr.orgs.org.auth import system_principal
from tgzr.orgs.org.modules import CommandRejected
from tgzr.orgs.org.reactor_exports import ReactorRun, export

A = system_principal("test")


def _declare(org, service_id: str, **kw) -> str:
    payload = {
        "name": "deadline-bridge",
        "package": "acme.bridge",
        "version": "1.2.0",
        "publisher": "platform",
        "service_id": service_id,
        "placement": "lan",
    }
    payload.update(kw)
    return org.commands.execute(A, "org.Reactor", "declare", payload).aggregate_id


def _rows(org):
    org.catch_up()
    return {r.name: r for r in org.queries.run(A, "org", "reactors", NoParams())}


def test_declarations_need_an_accepted_publisher_and_an_active_service(org):
    sid = add_service(org, "bridge-client")
    with pytest.raises(CommandRejected, match="publisher 'evil' is not accepted"):
        _declare(org, sid, publisher="evil")
    with pytest.raises(CommandRejected, match="no active service nope"):
        _declare(org, "nope")
    _declare(org, sid)
    org.catch_up()
    with pytest.raises(CommandRejected, match="already declared"):
        _declare(org, sid)
    row = _rows(org)["deadline-bridge"]
    assert (row.package, row.version, row.placement, row.online, row.seen_at) == (
        "acme.bridge",
        "1.2.0",
        "lan",
        False,
        None,
    )


def test_heartbeats_show_the_health_and_only_the_reactors_service_may_send_them(org, issuer):
    sid = add_service(org, "bridge-client")
    other_sid = add_service(org, "other-client")
    rid = _declare(org, sid)
    org.catch_up()
    with TestClient(create_app(org)) as http:
        own = {"Authorization": f"Bearer {service_token(org, sid)}"}
        other = {"Authorization": f"Bearer {service_token(org, other_sid)}"}
        assert (
            http.post(
                "/admin/reactors/deadline-bridge/heartbeat", json={"position": 1, "version": "1.2.0"}, headers=own
            ).status_code
            == 204
        )
        assert (
            http.post("/admin/reactors/deadline-bridge/heartbeat", json={"position": 1}, headers=other).status_code
            == 403
        )
        assert http.post("/admin/reactors/nobody/heartbeat", json={"position": 1}, headers=own).status_code == 403
        row = _rows(org)["deadline-bridge"]
        assert row.online and row.running_version == "1.2.0" and row.position == 1
        assert row.behind == org.store.max_position() - 1
        org.commands.execute(A, "org.Reactor", "remove", {}, rid)
        org.catch_up()
        assert (
            http.post("/admin/reactors/deadline-bridge/heartbeat", json={"position": 2}, headers=own).status_code == 403
        )
    assert "deadline-bridge" not in _rows(org)


def test_exports_run_the_declared_version_with_the_reactors_settings():
    run = ReactorRun(
        name="deadline-bridge",
        package="acme.bridge",
        version="1.2.0",
        org_url="https://org.example",
        client_id="bridge-client",
        index="https://pkgs.example/simple",
    )
    assert run.command == [
        "uvx",
        "--index",
        "https://pkgs.example/simple",
        "--from",
        "acme.bridge==1.2.0",
        "acme.bridge",
        "run",
    ]
    compose = export(run, "compose")
    assert "tgzr-reactor-deadline-bridge:" in compose and 'TGZR_REACTOR_CLIENT_ID: "bridge-client"' in compose
    assert "env_file:" in compose and "SECRET=" not in compose.replace("TGZR_REACTOR_CLIENT_SECRET=<", "")
    systemd = export(run, "systemd")
    assert (
        "ExecStart=/usr/bin/env uvx --index https://pkgs.example/simple --from acme.bridge==1.2.0 acme.bridge run"
        in systemd
    )
    assert "EnvironmentFile=/etc/tgzr-reactor-deadline-bridge.env" in systemd and "Restart=on-failure" in systemd
    winsw = export(run, "winsw")
    assert (
        "<id>tgzr-reactor-deadline-bridge</id>" in winsw
        and '<env name="TGZR_REACTOR_ORG_URL" value="https://org.example"/>' in winsw
    )
    with pytest.raises(ValueError, match="unknown format"):
        export(run, "k8s")

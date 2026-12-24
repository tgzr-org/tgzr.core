"""The example reactor against a live org (milestone M2, "Reactors").

A real org (uvicorn in a thread, the directory and tasks modules), a service
principal registered like ``tgzr.orgs.org services create`` does, and the
example reactor from ``tgzr.orgs.reactors.example`` following the log over SSE.
The service token comes from the test issuer (``StaticToken``), which stands in
for the identity provider's client credentials grant.

Acceptance: "the example reactor processes a duplicated event once". The
onboarding rule creates a ``task`` entity under a project, then assigns it
(``tasks.Assignment``). The replay sends the same ``Idempotency-Key``
headers to ``POST /commands``, and the org answers with the first results (``replayed``)
instead of creating a second task entity.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from typing import Any

import pytest

pytest.importorskip("tgzr.orgs.reactors.example")

from org_conftest import add_service, grant, new_project, service_client_id, service_token, sync_access  # noqa: E402
from tgzr.orgs.connect import OrgSession, StaticToken  # noqa: E402
from tgzr.orgs.org.auth import system_principal  # noqa: E402
from tgzr.orgs.reactors.example.config import Settings  # noqa: E402
from tgzr.orgs.reactors.example.rules import reactor  # noqa: E402

CLIENT_ID = "onboarding-reactor"
HR = system_principal("hr")  # stands in for people using the desktop apps


def _until(check: Callable[[], Any], timeout: float = 20.0) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError("condition not reached")


class Running:
    """The reactor in a background thread, as ``tgzr.orgs.reactors.example run`` runs it."""

    def __init__(self, settings: Settings, session: OrgSession) -> None:
        self.stop = threading.Event()
        self.errors: list[BaseException] = []

        def target() -> None:
            try:
                reactor.run(settings, session=session, stop=self.stop, reconnect_delay=0.1)
            except BaseException as e:  # noqa: BLE001
                self.errors.append(e)

        self.thread = threading.Thread(target=target, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.stop.set()
        self.thread.join(timeout=15)
        assert not self.thread.is_alive()
        assert not self.errors, self.errors


def _task_entities_created(org) -> list[Any]:
    return [
        e for e in org.store.read(after=0) if e.event_type == "entities.Entity.Created" and e.data.get("type") == "task"
    ]


def _assigned(org) -> list[Any]:
    return [e for e in org.store.read(after=0) if e.event_type == "tasks.Assignment.Assigned"]


def test_the_example_reactor_processes_a_duplicated_event_once(org, live_org, issuer, tmp_path, caplog):
    project = new_project(org, "ONBOARDING")
    # A member service (directory, tasks), editor of the project it fills.
    sid = add_service(org, CLIENT_ID, "member")
    grant(org, f"entity:{project}#editor@service:{service_client_id(CLIENT_ID)}")
    sync_access(org)
    session = OrgSession(live_org, StaticToken(service_token(org, sid)))
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        org_url=live_org,
        onboarding_project=project,
        state_file=tmp_path / "state.json",
        dead_letter_file=tmp_path / "dead.json",
        start="beginning",
        backoff_start=0.05,
        backoff_max=0.5,
    )

    def board() -> list[dict[str, Any]]:
        return session.query("tasks.board", {"include_done": True})

    def checkpoint() -> int:
        try:
            return json.loads(settings.state_file.read_text())["position"]
        except (OSError, ValueError):  # missing, or being replaced (Windows)
            return -1

    ada = org.commands.execute(HR, "directory.Person", "register", {"name": "Ada", "email": "ada@acme.test"})

    # 1. a new person gets an onboarding task, created by the service
    with caplog.at_level(logging.INFO, logger="tgzr.orgs.reactors.example"):
        run = Running(settings, session)
        rows = _until(lambda: [r for r in board() if r["name"] == "Onboard Ada" and r["assignee_id"]])
        _until(lambda: checkpoint() >= ada.position)
        run.close()
    assert rows[0]["assignee_id"] == ada.aggregate_id and rows[0]["parent_id"] == project
    created = _task_entities_created(org)
    assigned = _assigned(org)
    # one task per registered person (the fixture's members are people too), each assigned once
    assert [e.data["name"] for e in created].count("Onboard Ada") == 1
    assert sorted(e.stream_id for e in assigned) == sorted(e.stream_id for e in created)
    assert {e.actor for e in created + assigned} == {f"tgzr-org|{service_client_id(CLIENT_ID)}"}
    first_board = sorted((r["id"], r["name"], r["assignee_id"]) for r in board())
    assert "was already created" not in caplog.text

    # 2. the same events again (a crash before the checkpoint was saved, a restore):
    #    same idempotency keys, the org replays, nothing is created twice
    caplog.clear()
    # the last event the reactor receives (later ones may be of other types)
    last = max(e.position for e in org.store.read(after=0) if e.event_type in reactor.event_types)
    settings.state_file.write_text(json.dumps({"org": live_org, "position": 0}))
    with caplog.at_level(logging.INFO, logger="tgzr.orgs.reactors.example"):
        run = Running(settings, session)
        _until(lambda: checkpoint() >= last)
        run.close()
    assert sorted((r["id"], r["name"], r["assignee_id"]) for r in board()) == first_board
    assert len(_task_entities_created(org)) == len(created)
    assert len(_assigned(org)) == len(assigned)
    assert "Onboard Ada" in caplog.text and "was already created" in caplog.text
    assert not settings.dead_letter_file.exists()  # nothing was parked
    session.close()

"""The status module on the org (V3-D75): schemes from modules, chosen per entity type with
a cascading setting; the org refuses statuses outside the entity's scheme on create and
change_status; the schemes and choices queries."""

from __future__ import annotations

import pytest
from org_conftest import *  # noqa: F403 - the org fixtures (org, issuer...)
from org_conftest import ISSUER, grant, member_token, sync_access
from tgzr.orgs.modules.status.contract import MEANINGS, StatusDef, StatusSettings, choices, scheme_key, schemes
from tgzr.orgs.modules.status.server import BASIC, PRODUCTION, SchemeProvider
from tgzr.orgs.modules.status.server import module as status_module
from tgzr.orgs.org.auth import system_principal
from tgzr.orgs.org.modules import CommandRejected, Module, ModuleDefinitionError

A = system_principal("test")

REVIEW = SchemeProvider(
    "review",
    "Review",
    (
        StatusDef(code="wip", label="WIP", color="blue", meaning="in_progress"),
        StatusDef(code="ok", label="OK", color="green", meaning="done"),
    ),
)

TICKETS = SchemeProvider(
    "tickets",
    "Tickets",
    (StatusDef(code="open", label="Open", color="blue", meaning="in_progress"),),
    default_for=("ticket",),
)

extra = Module(
    namespace="status_review",
    version="1.0.0",
    publisher="platform",
    org_api=">=3,<4",
    requires=("status",),
    contributes={"status.schemes": [REVIEW, TICKETS]},
)


@pytest.fixture
def first_party_modules():
    return [status_module, extra]


def _tree(org):
    org.seed_access()
    org.seed_entity_types()
    org.commands.execute(
        A, "entities.EntityType", "define", {"name": "shot", "title": "Shot", "allowed_parents": ["project"]}
    )
    org.catch_up()
    px = _make(org, "project", "PX")
    py = _make(org, "project", "PY")
    org.catch_up()
    return px, py


def _make(org, t, code, parent=None, status=""):
    found = org.commands.execute(
        A, "entities.Entity", "create", {"type": t, "code": code, "parent_id": parent, "status": status}
    ).aggregate_id
    org.catch_up()
    return found


def _set(org, entity_id, by_type):
    org.commands.execute(
        A, "settings.Value", "set", {"entity_id": entity_id, "key": "status.scheme", "values": {"by_type": by_type}}
    )
    org.catch_up()


def _status(org, entity_id, status):
    org.commands.execute(A, "entities.Entity", "change_status", {"status": status}, aggregate_id=entity_id)
    org.catch_up()


def test_statuses_follow_the_scheme_of_the_entity_type_where_it_is(org):
    px, py = _tree(org)
    free = _make(org, "shot", "SH000", px, status="anything goes")  # no scheme yet: free text
    _set(org, None, {"shot": "basic"})
    _set(org, px, {"shot": "review"})  # PX's shots: another scheme, PY keeps the org's

    _make(org, "shot", "SH010", px, status="wip")
    with pytest.raises(CommandRejected, match="not a status of the scheme Review of shot entities"):
        _make(org, "shot", "SH020", px, status="todo")
    sh = _make(org, "shot", "SH030", py, status="todo")
    _status(org, sh, "done")
    with pytest.raises(CommandRejected, match="expected one of: todo, in_progress, done, cancel"):
        _status(org, sh, "wip")
    _status(org, sh, "")  # none yet: always allowed
    _status(org, px, "whatever")  # projects have no scheme

    # an existing status the scheme does not have stays until someone changes it
    row = org.queries.run(A, "entities", "get", {"id": free})
    assert row.status == "anything goes"
    with pytest.raises(CommandRejected):
        _status(org, free, "anything else")

    effective = org.queries.run(A, "settings", "effective", {"entity_id": sh, "key": "status.scheme"})
    assert StatusSettings.model_validate(effective.values).by_type.root == {"shot": "basic"}
    assert scheme_key.name == "status.scheme"


def test_a_module_brings_the_scheme_of_its_own_types(org):
    px, _py = _tree(org)
    org.commands.execute(
        A, "entities.EntityType", "define", {"name": "ticket", "title": "Ticket", "allowed_parents": ["project"]}
    )
    org.catch_up()
    ticket = _make(org, "ticket", "T1", px, status="open")
    with pytest.raises(CommandRejected, match="scheme Tickets"):
        _status(org, ticket, "done")
    [row] = org.queries.run(A, "status", "choices", {"entity_ids": [ticket]})
    assert (row.scheme, [s.code for s in row.statuses]) == ("tickets", ["open"])
    _set(org, px, {"ticket": "basic"})  # chosen: this one instead
    _status(org, ticket, "done")


def test_a_scheme_must_be_installed(org):
    px, _py = _tree(org)
    with pytest.raises(CommandRejected, match="install the org module providing it"):
        _set(org, px, {"shot": "nope"})


def test_members_read_the_schemes_and_their_choices(org, issuer):
    px, py = _tree(org)
    _set(org, None, {"shot": "basic"})
    _set(org, px, {"shot": "production"})
    a = _make(org, "shot", "SH010", px)
    b = _make(org, "shot", "SH010", py)
    ben = org.authenticator.authenticate(member_token(org, issuer, "ben"))
    for project in (px, py):  # a member reads the entities they hold a relation on (V3-D84)
        grant(org, f"entity:{project}#viewer@user:{ISSUER}|ben")
    sync_access(org)
    org.catch_up()

    rows = org.queries.run(ben, "status", "schemes", {})
    assert [r.name for r in rows] == ["basic", "production", "review", "tickets"]
    assert schemes.name == "status.schemes"

    found = org.queries.run(ben, "status", "choices", {"entity_ids": [b, a, px, "missing"]})
    assert [(r.entity_id, r.scheme) for r in found] == [(b, "basic"), (a, "production"), (px, None)]
    assert [s.code for s in found[1].statuses][:3] == ["waiting", "ready", "in_progress"]
    assert [s.meaning for s in found[1].statuses][:3] == ["waiting", "not_started", "in_progress"]
    assert found[2].statuses == [] and found[2].installed
    assert choices.name == "status.choices"


def _a(label):
    return StatusDef(code="a", label=label, color="grey", meaning="not_started")


def test_a_scheme_is_named_and_has_distinct_statuses():
    with pytest.raises(ModuleDefinitionError, match="expected"):
        SchemeProvider("Bad Name", "Bad", (_a("A"),))
    with pytest.raises(ModuleDefinitionError, match="no status"):
        SchemeProvider("empty", "Empty", ())
    with pytest.raises(ModuleDefinitionError, match="a given twice"):
        SchemeProvider("twice", "Twice", (_a("A"), _a("B")))


def test_a_status_has_a_code_a_label_a_color_and_a_meaning():
    with pytest.raises(ValueError, match="meaning"):
        StatusDef(code="a", label="A", color="grey", meaning="finished")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="color"):
        StatusDef(code="a", label="A", meaning="done")  # type: ignore[call-arg]
    assert {s.meaning for s in BASIC.statuses + PRODUCTION.statuses} == set(MEANINGS)


def test_choices_fold_once_per_level_but_see_an_entity_s_own_value(org):
    """Siblings share their parent's fold; one setting the key on itself gets its own."""
    px, _py = _tree(org)
    _set(org, px, {"shot": "production"})
    a = _make(org, "shot", "SH010", px)
    b = _make(org, "shot", "SH020", px)
    _set(org, b, {"shot": "review"})  # on the shot itself
    found = org.queries.run(A, "status", "choices", {"entity_ids": [a, b, px]})
    assert [(r.entity_id, r.scheme) for r in found] == [(a, "production"), (b, "review"), (px, None)]

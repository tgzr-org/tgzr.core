"""RFC 9457 problem documents and their stable codes (api.md, "Errors")."""

from __future__ import annotations

import pickle

import pytest
from tgzr.orgs.contract import PROBLEM_BASE, PROBLEM_MEDIA_TYPE, Problem, ProblemCode, ProblemError

API_CODES = [
    "not_found",
    "validation",
    "permission_denied",
    "rejected",
    "conflict",
    "idempotency_key_reused",
    "projection_lagging",
    "projection_rebuilding",
    "unauthenticated",
    "membership_required",
    "rate_limited",
    "payload_too_large",
    "lock_unavailable",
    "link_required",
]

STATUSES = {
    "not_found": 404,
    "validation": 422,
    "permission_denied": 403,
    "rejected": 400,
    "conflict": 409,
    "idempotency_key_reused": 422,
    "projection_lagging": 503,
    "projection_rebuilding": 503,
    "unauthenticated": 401,
    "membership_required": 403,
    "rate_limited": 429,
    "payload_too_large": 413,
}


def test_constants():
    assert PROBLEM_BASE == "https://tgzr.net/problems/"
    assert PROBLEM_MEDIA_TYPE == "application/problem+json"


def test_codes_are_exactly_api_md():
    assert [c.value for c in ProblemCode] == API_CODES


@pytest.mark.parametrize("code", list(ProblemCode))
def test_every_code_has_title_and_status(code: ProblemCode):
    assert code.default_title and code.default_title[0].isupper()
    assert 400 <= code.default_status < 600
    assert code.type_uri == PROBLEM_BASE + code.value
    if code.value in STATUSES:
        assert code.default_status == STATUSES[code.value]


def test_problem_of_with_extras():
    p = Problem.of(
        "permission_denied",
        "tasks:write is needed on entity:8c0e (shot SH010)",
        permission="tasks:write",
        object="entity:8c0e",
    )
    assert p.type == "https://tgzr.net/problems/permission_denied"
    assert p.title == "Permission denied"
    assert p.status == 403
    assert p.code == "permission_denied"
    assert p.known_code is ProblemCode.PERMISSION_DENIED
    assert p.get("permission") == "tasks:write"
    assert p.get("missing", 7) == 7
    body = p.body()
    assert body["object"] == "entity:8c0e"
    assert "instance" not in body
    assert Problem.model_validate(body) == p


def test_problem_of_accepts_the_enum_and_refuses_unknown_codes():
    assert Problem.of(ProblemCode.PROJECTION_LAGGING, "wait", retry_after=2).get("retry_after") == 2
    with pytest.raises(ValueError, match="unknown problem code 'nope'"):
        Problem.of("nope", "x")


def test_problem_codes_from_elsewhere():
    future = Problem.model_validate({"type": PROBLEM_BASE + "brand_new", "title": "New", "status": 400})
    assert future.code == "brand_new"
    assert future.known_code is None
    blank = Problem.model_validate({"title": "Teapot", "status": 418})
    assert blank.type == "about:blank"
    assert blank.code is None


def test_problem_error_str_is_the_detail():
    err = ProblemError.of("rejected", "The ticket is already closed.")
    assert str(err) == "The ticket is already closed."
    assert err.code == "rejected"
    assert err.status == 400
    assert err.problem.title == "Command rejected"
    assert "rejected" in repr(err)
    with pytest.raises(ProblemError) as info:
        raise err
    assert info.value.problem.detail == "The ticket is already closed."


def test_problem_error_falls_back_to_the_title():
    assert str(ProblemError(Problem.model_validate({"title": "Conflict", "status": 409}))) == "Conflict"


def test_problem_error_pickles():
    err = ProblemError.of("conflict", "Someone changed it first.")
    again = pickle.loads(pickle.dumps(err))
    assert str(again) == str(err)
    assert again.problem == err.problem

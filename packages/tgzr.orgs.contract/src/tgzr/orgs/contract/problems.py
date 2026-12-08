"""Problem documents: every org API error, as RFC 9457 ``application/problem+json``.

The ``type`` of a problem is ``PROBLEM_BASE + <code>``, where the code is one
of the stable :class:`ProblemCode` values (api.md, "Errors"). ``detail`` is
always written for a person; extra members name what the problem is about::

    {"type": "https://tgzr.net/problems/permission_denied", "title": "Permission denied",
     "status": 403, "detail": "tasks:write is needed on entity:8c0e… (shot SH010)",
     "permission": "tasks:write", "object": "entity:8c0e…"}

Servers build one with :meth:`Problem.of`; clients raise :class:`ProblemError`.
"""

from __future__ import annotations

import sys
from typing import Any

from pydantic import BaseModel, ConfigDict

__all__ = [
    "PROBLEM_BASE",
    "PROBLEM_MEDIA_TYPE",
    "Problem",
    "ProblemCode",
    "ProblemError",
]

if sys.version_info >= (3, 11):
    from enum import StrEnum
else:  # Python 3.10 (an app's embedded Python): str() is the value, as StrEnum's
    from enum import Enum

    class StrEnum(str, Enum):
        def __str__(self) -> str:
            return str(self.value)


PROBLEM_BASE = "https://tgzr.net/problems/"
PROBLEM_MEDIA_TYPE = "application/problem+json"


class ProblemCode(StrEnum):
    """The stable problem codes. Their values never change (they are public API)."""

    NOT_FOUND = "not_found"
    VALIDATION = "validation"
    PERMISSION_DENIED = "permission_denied"
    REJECTED = "rejected"
    CONFLICT = "conflict"
    IDEMPOTENCY_KEY_REUSED = "idempotency_key_reused"
    PROJECTION_LAGGING = "projection_lagging"
    PROJECTION_REBUILDING = "projection_rebuilding"
    UNAUTHENTICATED = "unauthenticated"
    MEMBERSHIP_REQUIRED = "membership_required"
    RATE_LIMITED = "rate_limited"
    PAYLOAD_TOO_LARGE = "payload_too_large"
    LOCK_UNAVAILABLE = "lock_unavailable"
    LINK_REQUIRED = "link_required"

    @property
    def type_uri(self) -> str:
        """The problem ``type``: ``PROBLEM_BASE + code``."""
        return PROBLEM_BASE + self.value

    @property
    def default_title(self) -> str:
        """The default title: a short, fixed summary of the problem type."""
        return _DEFAULTS[self][0]

    @property
    def default_status(self) -> int:
        """The default HTTP status."""
        return _DEFAULTS[self][1]


_DEFAULTS: dict[ProblemCode, tuple[str, int]] = {
    ProblemCode.NOT_FOUND: ("Not found", 404),
    ProblemCode.VALIDATION: ("Validation failed", 422),
    ProblemCode.PERMISSION_DENIED: ("Permission denied", 403),
    ProblemCode.REJECTED: ("Command rejected", 400),
    ProblemCode.CONFLICT: ("Conflict", 409),
    ProblemCode.IDEMPOTENCY_KEY_REUSED: ("Idempotency key reused", 422),
    ProblemCode.PROJECTION_LAGGING: ("Projection lagging", 503),
    ProblemCode.PROJECTION_REBUILDING: ("Projection rebuilding", 503),
    ProblemCode.UNAUTHENTICATED: ("Not signed in", 401),
    ProblemCode.MEMBERSHIP_REQUIRED: ("Membership required", 403),
    ProblemCode.RATE_LIMITED: ("Too many requests", 429),
    ProblemCode.PAYLOAD_TOO_LARGE: ("Payload too large", 413),
    ProblemCode.LOCK_UNAVAILABLE: ("Lock file unavailable", 404),
    ProblemCode.LINK_REQUIRED: ("Org link required", 403),
}


class Problem(BaseModel):
    """An RFC 9457 problem document. Extra members (``permission``, ``object``,
    ``retry_after``...) are kept: read them with :meth:`get` or ``model_extra``."""

    model_config = ConfigDict(frozen=True, extra="allow")

    type: str = "about:blank"
    title: str = ""
    status: int = 500
    detail: str = ""
    instance: str | None = None

    @classmethod
    def of(cls, code: ProblemCode | str, detail: str, **extra: Any) -> Problem:
        """The problem for a stable ``code``, with its default title and status.

        ``detail`` is written for a person and says what to do next. ``extra``
        members are added to the document (``permission=``, ``object=``...).
        """
        try:
            known = ProblemCode(code)
        except ValueError:
            codes = ", ".join(c.value for c in ProblemCode)
            raise ValueError(f"unknown problem code {code!r}; use one of: {codes}") from None
        return cls.model_validate(
            {
                "type": known.type_uri,
                "title": known.default_title,
                "status": known.default_status,
                "detail": detail,
                **extra,
            }
        )

    @property
    def code(self) -> str | None:
        """The code after ``PROBLEM_BASE`` (possibly one this client does not
        know yet), or ``None`` for a problem type outside ``PROBLEM_BASE``."""
        if self.type.startswith(PROBLEM_BASE):
            return self.type[len(PROBLEM_BASE) :]
        return None

    @property
    def known_code(self) -> ProblemCode | None:
        """The :class:`ProblemCode`, or ``None`` if this client does not know it."""
        code = self.code
        if code is None:
            return None
        try:
            return ProblemCode(code)
        except ValueError:
            return None

    def get(self, name: str, default: Any = None) -> Any:
        """An extra member, such as ``"permission"`` or ``"retry_after"``."""
        return (self.model_extra or {}).get(name, default)

    def body(self) -> dict[str, Any]:
        """The JSON document to send, without empty optional members."""
        return self.model_dump(mode="json", exclude_none=True)


class ProblemError(Exception):
    """An org API error, raised by clients. ``str()`` is the problem's ``detail``,
    written for a person (its title when the detail is empty)."""

    def __init__(self, problem: Problem) -> None:
        super().__init__(problem)
        self.problem = problem

    @classmethod
    def of(cls, code: ProblemCode | str, detail: str, **extra: Any) -> ProblemError:
        """Shortcut for ``ProblemError(Problem.of(code, detail, **extra))``."""
        return cls(Problem.of(code, detail, **extra))

    @property
    def code(self) -> str | None:
        return self.problem.code

    @property
    def status(self) -> int:
        return self.problem.status

    def __str__(self) -> str:
        return self.problem.detail or self.problem.title or self.problem.type

    def __repr__(self) -> str:
        return f"ProblemError({self.problem.code or self.problem.type!r}, status={self.problem.status}, detail={str(self)!r})"

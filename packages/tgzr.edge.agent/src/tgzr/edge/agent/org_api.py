"""The two org calls the agent makes, over HTTP with the broker's token:

* ``POST /queries {"query": "environments.context", "params": {...}}``:
  ``spec_hash``, ``lock_hash``, ``lock_url``, ``interpreter``, ``env``,
  ``indexes``, ``explain`` (the result of the api.md query envelope);
* ``GET /locks/{lock_hash}``: the lock's text.

A network failure raises :class:`OrgUnreachable` (the caller may go offline);
an answer the org refuses raises :class:`OrgRefused` with its detail.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx

__all__ = ["ContextAnswer", "OrgApi", "OrgRefused", "OrgUnreachable"]


class OrgUnreachable(Exception):
    pass


class OrgRefused(Exception):
    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class ContextAnswer:
    spec_hash: str
    lock_hash: str
    lock_url: str = ""
    interpreter: str = ""
    env: dict[str, str | None] = field(default_factory=dict[str, "str | None"])
    indexes: list[str] = field(default_factory=list[str])
    explain: Any = None

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> ContextAnswer:
        return cls(
            spec_hash=str(data["spec_hash"]),
            lock_hash=str(data["lock_hash"]),
            lock_url=str(data.get("lock_url") or ""),
            interpreter=str(data.get("interpreter") or ""),
            env=dict(data.get("env") or {}),
            indexes=list(data.get("indexes") or []),
            explain=data.get("explain"),
        )

    def to_json(self) -> dict[str, Any]:
        return {
            "spec_hash": self.spec_hash,
            "lock_hash": self.lock_hash,
            "lock_url": self.lock_url,
            "interpreter": self.interpreter,
            "env": self.env,
            "indexes": self.indexes,
            "explain": self.explain,
        }


def _detail(r: httpx.Response) -> str:
    try:
        body = r.json()
    except ValueError:
        return r.text[:300]
    if isinstance(body, dict):
        for key in ("detail", "title", "message", "error"):
            if body.get(key):
                return str(body[key])
    return str(body)[:300]


class OrgApi:
    """``token(org)`` gives the bearer; ``invalidate(org, token)`` is called once on a 401."""

    def __init__(
        self,
        token: Callable[[str], str],
        invalidate: Callable[[str, str], None] = lambda _org, _token: None,
        http: httpx.Client | None = None,
    ) -> None:
        self.token = token
        self.invalidate = invalidate
        self.http = http or httpx.Client(timeout=130)  # the org may resolve for up to 120 s

    def _call(
        self, org: str, method: str, path: str, json_body: Any = None, *, token: str | None = None
    ) -> httpx.Response:
        """``token``: use this bearer (a farm job's token, V3-D33) instead of the broker's."""
        url = org.rstrip("/") + path
        given = token
        for attempt in (1, 2):
            token = given or self.token(org)
            try:
                r = self.http.request(method, url, json=json_body, headers={"Authorization": f"Bearer {token}"})
            except httpx.TransportError as e:
                raise OrgUnreachable(f"{org} cannot be reached: {e}") from e
            if r.status_code == 401 and attempt == 1 and given is None:
                self.invalidate(org, token)
                continue
            if r.status_code >= 400:
                raise OrgRefused(f"{org} refused: {_detail(r)}", r.status_code)
            return r
        raise AssertionError("unreachable")

    def context(self, org: str, params: Mapping[str, Any]) -> ContextAnswer:
        r = self._call(org, "POST", "/queries", {"query": "environments.context", "params": dict(params)})
        body = r.json()
        result = body.get("result", body) if isinstance(body, dict) else body
        if not isinstance(result, dict) or "lock_hash" not in result:
            raise OrgRefused(f"{org} gave no lock for this context: {str(result)[:200]}")
        if not result.get("lock_hash"):
            # The org could not resolve the spec (uv's message in "error"), or not in time.
            why = str(result.get("error") or "").strip()
            profile = result.get("profile") or params.get("profile") or ""
            raise OrgRefused(
                f"{org} has no environment for this context ({profile}): "
                + (
                    f"its requirements do not resolve:\n{why[:3000]}"
                    if why
                    else "it was not resolved in time, try again"
                )
            )
        return ContextAnswer.from_json(result)

    def lock(self, org: str, lock_hash: str, *, token: str | None = None) -> str:
        return self._call(org, "GET", f"/locks/{lock_hash}", token=token).text

    def edge_requirements(self, org: str, params: Mapping[str, Any]) -> dict[str, Any]:
        """The ``edge_requirements`` answer (V3-D22): ``lock_hash``, ``lock_text``, ``conflicts``..."""
        query = str(httpx.QueryParams({k: str(v) for k, v in params.items()}))
        r = self._call(org, "GET", f"/queries/edge_requirements/edge_requirements?{query}")
        body = r.json()
        return body if isinstance(body, dict) else {}

    def publisher_policy(self, org: str) -> dict[str, Any]:
        """``org.publisher_policy``: ``{org: name, accepted: {publisher: index url}, default}`` (V3-D26)."""
        r = self._call(org, "POST", "/queries", {"query": "org.publisher_policy", "params": {}})
        body = r.json()
        result = body.get("result", body) if isinstance(body, dict) else body
        if not isinstance(result, dict):
            raise OrgRefused(f"{org} gave no publisher policy")
        return result

    def attention(self, org: str) -> int | None:
        """The optional ``org.attention`` query (desktop.md badges); None when the org has none."""
        try:
            r = self._call(org, "POST", "/queries", {"query": "org.attention", "params": {}})
        except OrgRefused as e:
            if e.status in (400, 404, 422):
                return None
            raise
        body = r.json()
        result = body.get("result", body) if isinstance(body, dict) else body
        if isinstance(result, dict):
            result = result.get("count", result.get("total"))
        try:
            return None if result is None else int(result)
        except (TypeError, ValueError):
            return None

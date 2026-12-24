"""The org calls the agent makes, over HTTP with the broker's token:
``edge_requirements`` (the org clients' UI environments and service connections),
``org.publisher_policy`` and the optional ``org.attention``.

A network failure raises :class:`OrgUnreachable`; an answer the org refuses raises
:class:`OrgRefused` with its detail.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

import httpx

__all__ = ["OrgApi", "OrgRefused", "OrgUnreachable"]


class OrgUnreachable(Exception):
    pass


class OrgRefused(Exception):
    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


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

    def _call(self, org: str, method: str, path: str, json_body: Any = None) -> httpx.Response:
        url = org.rstrip("/") + path
        for attempt in (1, 2):
            token = self.token(org)
            try:
                r = self.http.request(method, url, json=json_body, headers={"Authorization": f"Bearer {token}"})
            except httpx.TransportError as e:
                raise OrgUnreachable(f"{org} cannot be reached: {e}") from e
            if r.status_code == 401 and attempt == 1:
                self.invalidate(org, token)
                continue
            if r.status_code >= 400:
                raise OrgRefused(f"{org} refused: {_detail(r)}", r.status_code)
            return r
        raise AssertionError("unreachable")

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

"""Actions: the only behaviour a remote UI document can carry.

Each builder returns a plain JSON-able dict that the renderer knows how to perform. Pass one
action, or a list run in order, to an element's ``on_*`` parameter.
"""

from __future__ import annotations

from typing import Any, Literal, NotRequired, TypedDict

NotifyType = Literal["positive", "negative", "warning", "info", "ongoing"]
Values = list[str] | dict[str, str]


class Action(TypedDict):
    action: str
    url: NotRequired[str]
    new_tab: NotRequired[bool]
    params: NotRequired[dict[str, Any]]
    json: NotRequired[Any]
    values: NotRequired[dict[str, str]]
    target: NotRequired[str]
    message: NotRequired[str]
    type: NotRequired[NotifyType]
    marker: NotRequired[str]
    value: NotRequired[Any]
    name: NotRequired[str]
    args: NotRequired[dict[str, Any]]
    command: NotRequired[str]
    aggregate_id: NotRequired[str | None]
    expected_version: NotRequired[int]
    payload: NotRequired[dict[str, Any]]


def _values(values: Values | None) -> dict[str, str] | None:
    if values is None:
        return None
    return {marker: marker for marker in values} if isinstance(values, list) else dict(values)


def _clean(action: dict[str, Any]) -> Action:
    return {k: v for k, v in action.items() if v is not None}  # type: ignore[return-value]


def navigate(url: str, *, new_tab: bool = False) -> Action:
    """Go to ``url`` (a path of the frontend app, or an http(s) URL)."""
    return _clean({"action": "navigate", "url": url, "new_tab": new_tab or None})


def get(
    url: str, *, params: dict[str, Any] | None = None, values: Values | None = None, target: str | None = None
) -> Action:
    """HTTP GET ``url``. ``values`` (markers, or ``{field: marker}``) are added to the query params.

    A response that is a document is rendered into the container marked ``target``
    (an error without one); ``{"actions": [...]}`` is run; anything else is ignored.
    """
    return _clean({"action": "get", "url": url, "params": params, "values": _values(values), "target": target})


def post(
    url: str, *, json: dict[str, Any] | None = None, values: Values | None = None, target: str | None = None
) -> Action:
    """HTTP POST ``url`` with a JSON body: ``json`` plus ``values`` (markers, or ``{field: marker}``).

    The response is handled like :func:`get`'s. To run an org command, use :func:`command`:
    an org takes commands only as envelopes on ``POST /commands``.
    """
    return _clean({"action": "post", "url": url, "json": json, "values": _values(values), "target": target})


def command(
    name: str,
    aggregate_id: str | None = None,
    *,
    values: Values | None = None,
    payload: dict[str, Any] | None = None,
    expected_version: int | None = None,
    target: str | None = None,
) -> Action:
    """Run the org command ``name`` (``"<ns>.<Aggregate>.<command>"``): the way to change an org.

    The renderer POSTs the command envelope to ``<base_url>/commands``, with the user's own
    headers (their bearer token)::

        {"command": name, "aggregate_id": aggregate_id, "expected_version": expected_version,
         "payload": {**payload, **values}}

    ``aggregate_id`` is ``None`` for a creating command. ``values`` (markers, or
    ``{field: marker}``) are read from the marked inputs and merged over the static ``payload``.
    The response is handled like :func:`get`'s (a ``CommandResult`` is neither a document nor
    actions, so it is ignored: follow with ``notify`` and ``reload``). An error answered as
    ``application/problem+json`` fails the action with the problem's ``detail``.
    """
    return _clean(
        {
            "action": "command",
            "command": name,
            "aggregate_id": aggregate_id,
            "expected_version": expected_version,
            "payload": payload,
            "values": _values(values),
            "target": target,
        }
    )


def notify(message: str, *, type: NotifyType | None = None) -> Action:  # noqa: A002
    """Show a notification."""
    return _clean({"action": "notify", "message": message, "type": type})


def set_value(marker: str, value: Any) -> Action:
    """Set the value of the element marked ``marker``."""
    return {"action": "set_value", "marker": marker, "value": value}


def open(marker: str) -> Action:  # noqa: A001
    """Open the dialog or expansion marked ``marker``."""
    return {"action": "open", "marker": marker}


def close(marker: str) -> Action:
    """Close the dialog or expansion marked ``marker``."""
    return {"action": "close", "marker": marker}


def reload() -> Action:
    """Fetch again the document the renderer loaded with ``render_url`` and render it again."""
    return {"action": "reload"}


def custom(name: str, **args: Any) -> Action:
    """An app-specific action, performed by the handler registered as ``name`` in the renderer."""
    return {"action": "custom", "name": name, "args": args}

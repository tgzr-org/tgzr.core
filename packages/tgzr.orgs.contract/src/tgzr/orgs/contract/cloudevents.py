"""Stored events as CloudEvents 1.0, structured JSON mode (V3-D11, api.md "CloudEvents").

Events that leave the org (reactors, bridges, the farm, exports) travel as
CloudEvents. The mapping:

=========================  ==========================================================
CloudEvents attribute      From the stored event
=========================  ==========================================================
``id``                     ``event_id``
``source``                 ``<org url>/streams/<stream_type>/<stream_id>``
``type``                   ``event_type``
``subject``                ``access_object``
``time``                   ``occurred_at`` (RFC 3339; a naive time is taken as UTC)
``datacontenttype``        ``application/json``
``dataschema``             ``<org url>/schemas/<event_type>/v<schema_version>``
``data``                   ``data``
``tgzrposition``           ``position``
``tgzrstreamversion``      ``stream_version``
``traceparent``            ``traceparent`` (only when set)
``tgzrcorrelation``        ``correlation_id`` (only when set)
``tgzrcausation``          ``causation_id`` (only when set)
``tgzrcommand``            ``command_id`` (only when set)
``tgzractor``              ``actor``
``tgzrmodule``             ``module``
``tgzrapp``                ``app`` (only when not empty)
=========================  ==========================================================

The extensions beyond api.md's table (``tgzrstreamversion``, ``tgzrcommand``,
``tgzractor``, ``tgzrmodule``, ``tgzrapp``) make the round trip lossless:
``from_cloudevent(to_cloudevent(ev, url)) == ev``. Extension names are
lowercase letters and digits, as the CloudEvents spec requires. The stream id
is percent-encoded in ``source``, so any id survives the trip.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote, unquote

from .events import StoredEvent

__all__ = [
    "CLOUDEVENTS_MEDIA_TYPE",
    "CLOUDEVENTS_SPECVERSION",
    "from_cloudevent",
    "is_own_event",
    "to_cloudevent",
]

CLOUDEVENTS_SPECVERSION = "1.0"
CLOUDEVENTS_MEDIA_TYPE = "application/cloudevents+json"

_DATASCHEMA_VERSION = re.compile(r"/v(\d+)$")


def _org(org_url: str) -> str:
    return org_url.rstrip("/")


def _streams_prefix(org_url: str) -> str:
    return f"{_org(org_url)}/streams/"


def to_cloudevent(ev: StoredEvent, org_url: str) -> dict[str, Any]:
    """``ev`` as a CloudEvent in structured JSON mode (a JSON-ready dict).

    ``org_url`` is the org's public URL, such as ``"https://acme.tgzr.net"``.
    """
    org = _org(org_url)
    occurred = ev.occurred_at if ev.occurred_at.tzinfo else ev.occurred_at.replace(tzinfo=timezone.utc)
    ce: dict[str, Any] = {
        "specversion": CLOUDEVENTS_SPECVERSION,
        "id": ev.event_id,
        "source": f"{org}/streams/{ev.stream_type}/{quote(ev.stream_id, safe='')}",
        "type": ev.event_type,
        "subject": ev.access_object,
        "time": occurred.isoformat(),
        "datacontenttype": "application/json",
        "dataschema": f"{org}/schemas/{ev.event_type}/v{ev.schema_version}",
        "tgzrposition": ev.position,
        "tgzrstreamversion": ev.stream_version,
        "tgzractor": ev.actor,
        "tgzrmodule": ev.module,
    }
    optional = {
        "traceparent": ev.traceparent,
        "tgzrcorrelation": ev.correlation_id,
        "tgzrcausation": ev.causation_id,
        "tgzrcommand": ev.command_id,
        "tgzrapp": ev.app or None,
    }
    ce.update({k: v for k, v in optional.items() if v is not None})
    ce["data"] = ev.data
    return ce


def _required(ce: dict[str, Any], name: str) -> Any:
    value = ce.get(name)
    if value is None:
        raise ValueError(
            f"not a tgzr CloudEvent: the attribute {name!r} is missing "
            "(from_cloudevent reads events written by to_cloudevent)"
        )
    return value


def from_cloudevent(ce: dict[str, Any]) -> StoredEvent:
    """The stored event that :func:`to_cloudevent` turned into ``ce`` (its exact inverse).

    The stream type and id come from ``source``, the schema version from
    ``dataschema``. Raises ``ValueError`` naming the attribute when ``ce`` is
    not a tgzr CloudEvent.
    """
    if ce.get("specversion") != CLOUDEVENTS_SPECVERSION:
        raise ValueError(f"unsupported CloudEvents specversion {ce.get('specversion')!r}; expected '1.0'")
    source = str(_required(ce, "source"))
    head, _, quoted_id = source.rpartition("/")
    prefix, _, stream_type = head.rpartition("/")
    if not prefix.endswith("/streams") or not stream_type or not quoted_id:
        raise ValueError(f"CloudEvent source {source!r} is not '<org url>/streams/<stream_type>/<stream_id>'")
    dataschema = str(_required(ce, "dataschema"))
    match = _DATASCHEMA_VERSION.search(dataschema)
    if match is None:
        raise ValueError(f"CloudEvent dataschema {dataschema!r} does not end with '/v<schema_version>'")
    raw_time = str(_required(ce, "time"))
    # Python 3.10 (an app's embedded Python) reads no "Z" suffix
    time = datetime.fromisoformat(raw_time[:-1] + "+00:00" if raw_time.endswith("Z") else raw_time)
    return StoredEvent(
        position=int(_required(ce, "tgzrposition")),
        event_id=str(_required(ce, "id")),
        stream_type=stream_type,
        stream_id=unquote(quoted_id),
        stream_version=int(_required(ce, "tgzrstreamversion")),
        event_type=str(_required(ce, "type")),
        schema_version=int(match.group(1)),
        occurred_at=time,
        actor=str(_required(ce, "tgzractor")),
        app=str(ce.get("tgzrapp") or ""),
        module=str(_required(ce, "tgzrmodule")),
        command_id=ce.get("tgzrcommand"),
        correlation_id=ce.get("tgzrcorrelation"),
        causation_id=ce.get("tgzrcausation"),
        access_object=str(ce.get("subject") or "org:self"),
        traceparent=ce.get("traceparent"),
        data=dict(ce.get("data") or {}),
    )


def is_own_event(ce: dict[str, Any], org_url: str) -> bool:
    """Whether ``ce`` was emitted by the org at ``org_url`` (its ``source`` starts
    with ``<org url>/streams/``). Bridges use it to drop their own echoes."""
    source = ce.get("source")
    return isinstance(source, str) and source.startswith(_streams_prefix(org_url))

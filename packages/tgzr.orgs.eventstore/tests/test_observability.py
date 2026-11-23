"""Traces across the event log (observability.md "Traces across the event log", "Tests")."""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence

import pytest
from es_db import Db
from es_domain import AuditReaction, Person, PersonNames, Task, TaskTitles, append_tasks, ctx
from opentelemetry import trace
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from tgzr.orgs.eventstore import EventFilter, InternalFollower, StoredEvent

MARKER = "PII-MARKER-93c1e"


def _traceparent_ids(traceparent: str) -> tuple[int, int]:
    _version, trace_id, span_id, _flags = traceparent.split("-")
    return int(trace_id, 16), int(span_id, 16)


def _by_name(spans: Sequence[ReadableSpan], name: str) -> list[ReadableSpan]:
    return [s for s in spans if s.name == name]


def test_append_in_a_parent_span_stores_its_trace_context(db: Db, spans: InMemorySpanExporter) -> None:
    store = db.store()
    tracer = trace.get_tracer("estest")
    with tracer.start_as_current_span("tgzr.command estest.create") as parent:
        append_tasks(store, "a")
    ev = store.read()[0]
    assert ev.traceparent is not None
    trace_id, span_id = _traceparent_ids(ev.traceparent)
    assert trace_id == parent.get_span_context().trace_id
    (append_span,) = _by_name(spans.get_finished_spans(), "tgzr.append")
    assert append_span.parent is not None and append_span.parent.span_id == parent.get_span_context().span_id
    assert span_id == append_span.context.span_id  # the event points at its append span
    attrs = dict(append_span.attributes or {})
    assert attrs["tgzr.append.events"] == 1
    assert attrs["tgzr.append.first_position"] == 1 and attrs["tgzr.append.last_position"] == 1


def test_explicit_traceparent_wins(db: Db) -> None:
    store = db.store()
    tp = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"
    append_tasks(store, "a", traceparent=tp)
    assert store.read()[0].traceparent == tp


def test_follower_batch_span_links_to_the_events(db: Db, spans: InMemorySpanExporter) -> None:
    store = db.store()
    tracer = trace.get_tracer("estest")
    with tracer.start_as_current_span("one"):
        append_tasks(store, "a")
    with tracer.start_as_current_span("two"):
        append_tasks(store, "b")
    proj = TaskTitles()
    sched = db.scheduler(store, [proj])
    spans.clear()
    assert sched.run_until_idle()
    (follow,) = _by_name(spans.get_finished_spans(), f"tgzr.follow {proj.name}")
    linked = {(link.context.trace_id, link.context.span_id) for link in follow.links}
    expected = {_traceparent_ids(e.traceparent) for e in store.read() if e.traceparent}
    assert len(expected) == 2 and linked == expected
    attrs = dict(follow.attributes or {})
    assert attrs["tgzr.follower"] == proj.name and attrs["tgzr.events"] == 2


def test_reaction_commands_continue_the_follower_trace(db: Db, spans: InMemorySpanExporter) -> None:
    store = db.store()
    append_tasks(store, "a")
    reaction = AuditReaction()
    sched = db.scheduler(store, [reaction])
    spans.clear()
    assert sched.run_until_idle()
    (follow,) = _by_name(spans.get_finished_spans(), f"tgzr.follow {reaction.name}")
    audit = store.read(filter=EventFilter.of(stream_types=["estest.AuditEntry"]))[0]
    assert audit.traceparent is not None
    trace_id, _ = _traceparent_ids(audit.traceparent)
    assert trace_id == follow.context.trace_id  # the dispatched command is a child of the follower span


def test_no_span_or_log_record_contains_a_personal_value(
    db: Db, spans: InMemorySpanExporter, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    store = db.store()

    class FailsOnce(InternalFollower):
        """Makes the follower log a failure for an event holding personal data."""

        name = "estest.fails_once"
        persistent = False
        failed = False

        def handle(self, tx: object, events: Sequence[StoredEvent]) -> None:
            if not self.failed:
                self.failed = True
                raise RuntimeError(f"failed on {len(events)} events")

    sched = db.scheduler(store, [PersonNames(), FailsOnce()])
    tracer = trace.get_tracer("estest")
    with tracer.start_as_current_span("tgzr.command estest.register"):
        p = Person(name=MARKER, email=f"{MARKER}@example.test")
        store.append_aggregates(p, context=ctx())
        p.rename(name=f"{MARKER}-2")
        store.append_aggregates(p, context=ctx())
    assert sched.run_until_idle()
    store.append_aggregates(Task(title="no personal data"), context=ctx())
    assert sched.run_until_idle()
    exported = spans.get_finished_spans()
    assert exported
    for span in exported:
        dumped = span.to_json()
        assert MARKER not in dumped, f"span {span.name} holds a personal value"
    for record in caplog.records:
        assert MARKER not in record.getMessage()
        assert MARKER not in json.dumps(record.__dict__, default=str)

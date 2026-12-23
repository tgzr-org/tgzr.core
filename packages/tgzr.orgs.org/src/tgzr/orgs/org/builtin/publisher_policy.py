"""Built-in ``org`` module: the publisher policy (cross-org.md "Publisher policy",
V3-D26) and erasure records.

- ``org.PublisherPolicy`` (one stream): ``Set {accepted: {publisher: index url}}``
  and ``Reset``. The desktops this org manages build an environment only when
  every index of its lock is accepted. Without a policy, the org's own trusted
  publishers are accepted. **Linking never implies publisher trust.**
- Query ``org.publisher_policy`` (any authenticated caller: a member's agent
  reads it before building).
- ``org.Subject.Erased``: written when a data subject is erased
  (:meth:`Org.erase_subject`), so that bridges can forward erasures.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import JSON, Column, MetaData, String, Table, delete, insert, select
from tgzr.orgs.contract import NoParams
from tgzr.orgs.contract.builtins import org as contract
from tgzr.orgs.contract.builtins.org import (
    PUBLISHER_POLICY_STREAM_ID,
    PublisherPolicyRow,
    SetPublisherPolicy,
    SubjectErasedRow,
)
from tgzr.orgs.eventstore import AggregateNotFound
from tgzr.orgs.org.auth import AUTHENTICATED
from tgzr.orgs.org.builtin.org_module import module
from tgzr.orgs.org.modules import CommandCtx, CommandRejected, NoPayload, OrgAggregate, Projection, QueryCtx, event

PERM_POLICY_ADMIN = "org:publishers:admin"
PERM_SUBJECTS_ERASE = "org:subjects:erase"
# Seeing erasures (a bridge forwarding them, cross-org.md): narrower than erasing.
PERM_SUBJECTS_READ = "org:subjects:read"
POLICY_PROJECTION = "org.publisher_policy"


class PublisherPolicy(OrgAggregate):
    TOPIC = "org.PublisherPolicy"

    class Set(OrgAggregate.Event):
        TOPIC = "org.PublisherPolicy.Set"
        accepted: dict[str, str]

    class Reset(OrgAggregate.Event):
        TOPIC = "org.PublisherPolicy.Reset"

    @event(Set)
    def _set(self, accepted: dict[str, str]) -> None:
        self.accepted = dict(accepted)

    @event(Reset)
    def _reset(self) -> None:
        self.accepted = None


class Subject(OrgAggregate):
    TOPIC = "org.Subject"

    class Erased(OrgAggregate.Event):
        TOPIC = "org.Subject.Erased"
        subject_id: str

    @event(Erased)
    def _erased(self, subject_id: str) -> None:
        self.subject_id = subject_id


module.aggregate(PublisherPolicy, read_permission=AUTHENTICATED)
module.aggregate(Subject, read_permission=PERM_SUBJECTS_READ)


def _load(ctx: CommandCtx, cls: Any, stream_id: str) -> Any:
    try:
        return ctx.load(cls, stream_id)
    except AggregateNotFound:
        return cls.blank(stream_id)


@module.command(contract.set_publisher_policy, aggregate=PublisherPolicy, permission=PERM_POLICY_ADMIN)
def set_publisher_policy(ctx: CommandCtx, payload: SetPublisherPolicy) -> PublisherPolicy:
    """The publishers (name -> index URL) this org's members' desktops accept."""
    for name, url in payload.accepted.items():
        if not name or "://" not in url:
            raise CommandRejected(f"publisher {name!r}: give an index URL such as https://pkgs.example/simple")
    policy = _load(ctx, PublisherPolicy, PUBLISHER_POLICY_STREAM_ID)
    policy._set(accepted=dict(payload.accepted))
    return policy


@module.command(contract.reset_publisher_policy, aggregate=PublisherPolicy, permission=PERM_POLICY_ADMIN)
def reset_publisher_policy(ctx: CommandCtx, policy: PublisherPolicy, payload: NoPayload) -> None:
    """Back to the default: the org's own trusted publishers."""
    policy._reset()


@module.command(contract.record_subject_erased, aggregate=Subject, permission=PERM_SUBJECTS_ERASE)
def record_subject_erased(ctx: CommandCtx, payload: SubjectErasedRow) -> Subject:
    import uuid

    subject = Subject.blank(str(uuid.uuid4()))
    subject._erased(subject_id=payload.subject_id)
    return subject


policy_md = MetaData()
org_publisher_policy = Table(
    "org_publisher_policy",
    policy_md,
    Column("id", String(64), primary_key=True),
    Column("accepted", JSON, nullable=False),
)


class PublisherPolicyProjection(Projection):
    name = POLICY_PROJECTION
    metadata = policy_md
    event_types = frozenset({PublisherPolicy.Set.TOPIC, PublisherPolicy.Reset.TOPIC})

    def handle(self, conn, ev) -> None:
        conn.execute(delete(org_publisher_policy))
        if ev.event_type == PublisherPolicy.Set.TOPIC:
            conn.execute(insert(org_publisher_policy).values(id=ev.aggregate_id, accepted=dict(ev.data["accepted"])))


module.projection(PublisherPolicyProjection())


@module.query(contract.publisher_policy, permission=AUTHENTICATED, projections=(POLICY_PROJECTION,))
def publisher_policy(ctx: QueryCtx, params: NoParams) -> PublisherPolicyRow:
    """The publishers the desktops this org manages accept (V3-D26)."""
    row = ctx.conn.execute(select(org_publisher_policy.c.accepted)).first()
    settings = ctx.module.org.settings
    if row is None:
        # The desktops' policy names one index per publisher: each publisher's main one.
        accepted = {pub: idx[0] for pub in settings.trusted_publishers if (idx := settings.publisher_indexes(pub))}
        return PublisherPolicyRow(org=settings.name, accepted=accepted, default=True)
    return PublisherPolicyRow(org=settings.name, accepted=dict(row[0]), default=False)

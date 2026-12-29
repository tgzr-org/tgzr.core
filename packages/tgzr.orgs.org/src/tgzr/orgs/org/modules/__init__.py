"""Public API for module authors. Import from here only.

Everything else in ``tgzr.orgs.org`` is org-internal and may change without a
module API version bump.
"""

from tgzr.orgs.contract import NoPayload, OrgRelationRef
from tgzr.orgs.contract.builtins.entities import DefineEntityType
from tgzr.orgs.contract.builtins.org import Attention
from tgzr.orgs.eventstore import EventFilter, OrgAggregate, StoredEvent, event
from tgzr.orgs.org.blob_links import BlobPurpose
from tgzr.orgs.org.live import LiveTopic
from tgzr.orgs.org.modules.api import (
    CommandRejected,
    EdgeInfo,
    Module,
    ModuleDefinitionError,
    SettingsKey,
    StatusCheck,
)
from tgzr.orgs.org.modules.context import CommandCtx, ModuleContext, QueryCtx, ReactionCtx
from tgzr.orgs.org.peers import OrgUnreachable
from tgzr.orgs.org.projections import Projection
from tgzr.orgs.org.unique import UniqueValue

__all__ = [
    "Attention",
    "BlobPurpose",
    "CommandCtx",
    "CommandRejected",
    "DefineEntityType",
    "EdgeInfo",
    "EventFilter",
    "LiveTopic",
    "Module",
    "ModuleContext",
    "ModuleDefinitionError",
    "NoPayload",
    "OrgAggregate",
    "OrgRelationRef",
    "OrgUnreachable",
    "Projection",
    "QueryCtx",
    "ReactionCtx",
    "SettingsKey",
    "StatusCheck",
    "StoredEvent",
    "UniqueValue",
    "event",
]

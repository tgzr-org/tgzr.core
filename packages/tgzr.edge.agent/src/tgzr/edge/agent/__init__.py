"""The local agent (V3-D14, V3-D20, V3-D22): environments by lock hash, run
in an entity's context, the desktop token broker, and its local API on
127.0.0.1 behind the shared guard. One agent per OS user session."""

from ._version import __version__  # noqa: F401
from .agent import Agent, Offline, ProcessRecord, RunPlan, host_target
from .broker import NotSignedIn, TokenBroker
from .client import AgentClient, AgentError, BrokerTokenSource
from .clients import ClientManager, ClientSettings, ManagedClient
from .gc import ENV_BUDGET_GB, ENV_KEEP_DAYS, GcResult, collect
from .org_api import ContextAnswer, OrgApi, OrgRefused, OrgUnreachable
from .policy import AcceptAll, AcceptedIndexes, IndexRef, PolicyRefused, PublisherPolicy, index_env, lock_indexes
from .store import BuildFailed, BuildRequest, EnvInfo, EnvStore, UvBuilder, plain_error
from .ui_envs import ClientStartFailed, UiChain, UiEnvironments

__all__ = [
    "ENV_BUDGET_GB",
    "ENV_KEEP_DAYS",
    "AcceptAll",
    "AcceptedIndexes",
    "Agent",
    "AgentClient",
    "AgentError",
    "BrokerTokenSource",
    "BuildFailed",
    "BuildRequest",
    "ClientManager",
    "ClientSettings",
    "ClientStartFailed",
    "ManagedClient",
    "ContextAnswer",
    "EnvInfo",
    "EnvStore",
    "GcResult",
    "IndexRef",
    "NotSignedIn",
    "Offline",
    "OrgApi",
    "OrgRefused",
    "OrgUnreachable",
    "PolicyRefused",
    "ProcessRecord",
    "PublisherPolicy",
    "RunPlan",
    "TokenBroker",
    "UiChain",
    "UiEnvironments",
    "UvBuilder",
    "collect",
    "host_target",
    "index_env",
    "lock_indexes",
    "plain_error",
]

"""Helpers for tgzr reactors.

A reactor is an external process: a **service principal** of an org (V3-D12)
that follows the org's log over Server-Sent Events and calls module commands
and queries through ``tgzr.orgs.connect.OrgSession``.

* :mod:`.settings`: :class:`ReactorSettings` (org URL, client credentials,
  files, retry policy), :class:`MissingCredentials`;
* :mod:`.checkpoint`: :class:`Checkpoint`, where the reactor is in the log;
* :mod:`.dead_letters`: :class:`DeadLetters`, events a rule kept failing on;
* :mod:`.reactor`: :class:`Reactor` (rules, the loop), :class:`Context` (what
  a rule gets: ``ctx.command`` with automatic idempotency keys, ``ctx.query``),
  :class:`Skip`, :class:`Fatal`;
* :mod:`.bridge`: bridge building blocks between two orgs (:class:`Bridge`,
  :class:`MirrorRule`, echo-loop prevention, personal data rule, erasures);
* :mod:`.cli`: :func:`~.cli.reactor_main`, the ``check``, ``run`` and
  ``dead-letters`` commands.

The ``tgzr-org-reactor`` agent skill (:mod:`.agent_skills`) explains how to
write rules. ``tgzr.orgs.reactors.example`` is a complete reactor built on it.
"""

from tgzr.orgs.reactors.sdk.bridge import (
    Bridge,
    BridgeSettings,
    BridgeSide,
    Mirror,
    MirrorRule,
    PersonalDataRefused,
    bridged_from,
)
from tgzr.orgs.reactors.sdk.checkpoint import Checkpoint, CheckpointMismatch
from tgzr.orgs.reactors.sdk.dead_letters import DeadLetter, DeadLetters
from tgzr.orgs.reactors.sdk.reactor import Context, Fatal, Reactor, Rule, Runner, Skip, grants
from tgzr.orgs.reactors.sdk.settings import MissingCredentials, ReactorSettings

try:
    from tgzr.orgs.reactors.sdk._version import __version__
except ImportError:  # pragma: no cover - not built yet
    __version__ = "0.0.0"

__all__ = [
    "Bridge",
    "BridgeSettings",
    "BridgeSide",
    "Mirror",
    "MirrorRule",
    "PersonalDataRefused",
    "bridged_from",
    "Checkpoint",
    "CheckpointMismatch",
    "Context",
    "DeadLetter",
    "DeadLetters",
    "Fatal",
    "MissingCredentials",
    "Reactor",
    "ReactorSettings",
    "Rule",
    "Runner",
    "Skip",
    "__version__",
    "grants",
]

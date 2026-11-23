"""The light contract of tgzr orgs (V3-D10).

Importable without the org server or a database: module contracts, NiceApps,
reactors and DCC plugins depend on it. M1 provides the event types; M2 adds
the command/query envelopes, ``CommandRef``/``QueryRef`` and problem types.
"""

from ._version import __version__ as __version__
from .events import DomainEvent, StoredEvent, upcast, upcasters_of

__all__ = ["DomainEvent", "StoredEvent", "__version__", "upcast", "upcasters_of"]

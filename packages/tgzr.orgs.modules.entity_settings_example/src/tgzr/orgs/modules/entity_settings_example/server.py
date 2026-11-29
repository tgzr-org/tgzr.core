"""The org side: a module that only declares a settings key (V3-D49). No aggregates, events,
tables or migrations: the org's ``settings`` builtin stores, folds and checks the values."""

from __future__ import annotations

from tgzr.orgs.org.modules import Module
from tgzr.orgs.org.modules.api import SettingsKey

from . import contract
from ._version import __version__

__all__ = ["module"]

module = Module(
    namespace=contract.NAMESPACE,
    version=__version__,  # the lockstep version (V3-D3)
    publisher="platform",
    org_api=">=2,<3",
    description="Example: a color and a tag list per entity, inherited down the entity tree",
    # Whoever sees an entity may change its look (an example every member can try): entity
    # viewers, and members on the org root; reading stays settings:read. An org admin can
    # rebind the permission (access.Binding.Set).
    permissions={contract.PERM_EDIT: {"entity": "viewer", "org": "member"}},
    settings=[
        SettingsKey(
            contract.look,
            title="Look",
            description="A color and tags per entity, inherited from the levels above",
            write=contract.PERM_EDIT,
        )
    ],
)

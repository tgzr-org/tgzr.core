"""Modules built into tgzr.orgs.org (D46): always loaded, namespace reserved.

* ``org``: members, services and the join policy (D52, V3-D12, V3-D38), module changes (D47,
  :mod:`.module_changes`) and members (D52, :mod:`.members`).
* ``edge_requirements``: the home plugins desktops need (D48,
  :mod:`.edge_requirements`).
* ``entities``: the org's tree of typed entities (V3-D15, :mod:`.entities`).
* ``access``: relation tuples and permission bindings (V3-D16, :mod:`.access`).
* ``environments``: inherited Python requirements on entities and their
  locks (V3-D18, V3-D19, :mod:`.environments`).
* ``links``: links between orgs, an org acting as an org (V3-D25, V3-D38, :mod:`.links`);
  the ``org`` module also keeps the publisher policy (V3-D26, :mod:`.publisher_policy`).
* ``user_documents``: documents a member's edge apps keep, synced across
  their machines (D62, :mod:`.user_documents`).
* ``settings``: settings keys declared by modules, inherited down the entity
  tree (V3-D49, :mod:`.settings`); the ``org`` module also keeps reactor
  declarations and health (:mod:`.reactors`).
* ``secrets``: named secret values, granted per secret (V3-D62, :mod:`.secrets`).
* ``terms``: terms of use members agree to, required by modules (V3-D78, :mod:`.terms`).
* ``avatar``: what apps show for a member, their picture (V3-D81, :mod:`.avatar`).

Their module contexts get the ``Org`` as ``ctx.module.org``.
"""

from tgzr.orgs.org.builtin import blobs as _blobs  # noqa: F401  (registers on the module)
from tgzr.orgs.org.builtin import hosts as _hosts  # noqa: F401  (registers on the module)
from tgzr.orgs.org.builtin import members as _members  # noqa: F401  (registers on the module)
from tgzr.orgs.org.builtin import module_changes as _module_changes  # noqa: F401  (registers on the module)
from tgzr.orgs.org.builtin import publisher_policy as _publisher_policy  # noqa: F401  (registers on the module)
from tgzr.orgs.org.builtin import reactors as _reactors  # noqa: F401  (registers on the module)
from tgzr.orgs.org.builtin import services as _services  # noqa: F401  (registers on the module)
from tgzr.orgs.org.builtin.access import module as access_module
from tgzr.orgs.org.builtin.avatar import module as avatar_module
from tgzr.orgs.org.builtin.edge_requirements import module as edge_requirements_module
from tgzr.orgs.org.builtin.entities import module as entities_module
from tgzr.orgs.org.builtin.environments import module as environments_module
from tgzr.orgs.org.builtin.links import module as links_module
from tgzr.orgs.org.builtin.org_module import module as org_module
from tgzr.orgs.org.builtin.secrets import module as secrets_module
from tgzr.orgs.org.builtin.settings import module as settings_module
from tgzr.orgs.org.builtin.terms import module as terms_module
from tgzr.orgs.org.builtin.user_documents import module as user_documents_module

BUILTIN_MODULES = [
    org_module,
    entities_module,
    access_module,
    edge_requirements_module,
    user_documents_module,
    environments_module,
    links_module,
    settings_module,
    secrets_module,
    terms_module,
    avatar_module,
]

__all__ = ["BUILTIN_MODULES"]

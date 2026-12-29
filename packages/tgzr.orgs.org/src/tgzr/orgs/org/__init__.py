"""tgzr.orgs.org: the Collaboration Platform org."""

from ._version import __version__ as __version__  # written by hatch-vcs from the git tag

# Version of the interface modules are written against (tgzr.orgs.org.modules).
# Modules declare a compatible range, e.g. org_api=">=1,<2".
# 2.0 (V3-D30): pydantic events with schemas, contract-bound commands and queries
# (CommandRef/QueryRef), on= access objects, automatic idempotency keys.
# 2.1 (V3-D62, V3-D63): extension points (extension_points=, contributes=,
# ctx.module.contributions), object types (access_types=), ctx.module.secret.
# 2.2 (V3-D64): SettingsKey(levels="top_level", check=...).
# 2.3 (V3-D66): tgzr.orgs.org.levels (the chain of levels down the entity tree), shared
# with the settings fold (tgzr.orgs.contract.cascading.fold_levels); CommandRejected(reason=...);
# QueryCtx.query (another module's query, as the caller).
# 2.4 (V3-D75): ModuleContext.settings (a key's effective values on the org), the
# entities.status_checks extension point (StatusCheck).
# 3.0 (V3-D84/D85, v0.400 fresh start): no roles (EdgeInfo.groups/relations replace
# EdgeInfo.roles, Principal.roles is gone), org relations declared by modules
# (Module(org_relations=[OrgRelationRef(...)])), the environment hooks removed.
# 3.1 (V3-D89): Module(entity_types=...) and ReactionCtx.dispatch_entity; statements signed for
# other orgs (ModuleContext.sign_statement, verify_statement), linked_orgs, org_modules, org_url;
# member_actors, actor_names, actor_members; Attention; SettingsKey(levels="org");
# contributions("other.point").
# 3.2: background tasks (@module.background, BackgroundCtx), run while the org is up.
MODULE_API_VERSION = "3.2"

# Version of the contract org clients (NiceApps) are written against: checked
# against NiceApp(client_api=...) by tgzr.edge.nice_client (V3-D23), published in /info.
CLIENT_API_VERSION = "4.0"  # keep equal to tgzr.edge.nice_client.plugins.CLIENT_API_VERSION

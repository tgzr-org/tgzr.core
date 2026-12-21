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
MODULE_API_VERSION = "2.4"

# Version of the contract org clients (NiceApps) are written against: checked
# against NiceApp(client_api=...) by tgzr.edge.nice_client (V3-D23), published in /info.
CLIENT_API_VERSION = "3.8"  # keep equal to tgzr.edge.nice_client.plugins.CLIENT_API_VERSION

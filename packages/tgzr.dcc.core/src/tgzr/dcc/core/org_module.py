"""The org side of ``tgzr.dcc.core`` (installed with ``tgzr.dcc.core[org]``): a
module contribution adding the DCC's integration package (``tgzr.dcc.<name>``)
to every ``dcc:<name>`` environment, so the bootstrap always finds it
(dcc.md "Inside the DCC", step 3)."""

from __future__ import annotations

from tgzr.orgs.org.modules.api import EnvContext, Module

from ._version import __version__

__all__ = ["integration_requirements", "module"]


def integration_requirements(ctx: EnvContext) -> list[str]:
    if not ctx.dcc_name:
        return []
    return [f"tgzr.dcc.{ctx.dcc_name}"]


module = Module(
    namespace="dcc",
    version=__version__,  # the lockstep version (V3-D3)
    publisher="platform",
    org_api=">=2,<3",
    description="DCC sessions: adds tgzr.dcc.<name> to every dcc:<name> environment",
    environment_requirements=integration_requirements,
)

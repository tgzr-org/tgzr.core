"""The org side of naming (V3-D64, naming.md).

- **Schemes** are contributed to the extension point ``naming.schemes`` as
  :class:`SchemeProvider` (``default`` by this module); a module adding a scheme requires
  ``naming`` and installs the scheme's client package with ``edge_requirements``::

      module = Module(namespace="naming_typed", requires=("naming",),
                      contributes={"naming.schemes": [SchemeProvider("typed", "Typed", NoOptions)]}, ...)

- **The settings key** ``naming.scheme`` (V3-D49), on the org root and top-level
  entities only (``levels="top_level"``: the org root and its direct children, whatever their
  type). Its check refuses a scheme that is not installed,
  options not valid for the scheme, and options set without their scheme at the same level.
- **Schemes** (``naming.schemes``, ``naming:read``): the installed ones and their options'
  JSON Schema.
- No events and no tables: the names are computed on clients (``tgzr.libs.naming``).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError
from tgzr.orgs.contract import NoParams
from tgzr.orgs.org.modules import (
    CommandRejected,
    EdgeInfo,
    Module,
    ModuleContext,
    ModuleDefinitionError,
    QueryCtx,
    SettingsKey,
)

from . import contract
from ._version import __version__
from .contract import DEFAULT_SCHEME, NoOptions, SchemeInfo, check_scheme_name

__all__ = ["DEFAULT_PROVIDER", "SchemeProvider", "check_settings", "module", "providers"]

PERM_READ = "naming:read"
NICE_CLIENT = "tgzr.edge.nice_client"
LIBRARY = "tgzr.libs.naming"


@dataclass(frozen=True)
class SchemeProvider:
    """A naming scheme on the org: its name, its title and its options' model. Every field of
    ``options`` has a default, so a scheme chosen without options is valid. Its code is the
    client package's (entry point group ``tgzr.naming.schemes``, same name)."""

    name: str
    title: str
    options: type[BaseModel] = NoOptions
    description: str = ""

    def __post_init__(self) -> None:
        try:
            check_scheme_name(self.name)
        except ValueError as e:
            raise ModuleDefinitionError(str(e)) from None
        required = [n for n, f in self.options.model_fields.items() if f.is_required()]
        if required:
            raise ModuleDefinitionError(
                f"naming scheme {self.name!r}: every option needs a default ({', '.join(required)} has none)"
            )


DEFAULT_PROVIDER = SchemeProvider(
    DEFAULT_SCHEME, "Codes", description="Each entity's folder is its code; files are <code>[-<name>][-v###].<ext>"
)


def providers(ctx: ModuleContext) -> dict[str, SchemeProvider]:
    """The installed schemes by name; two modules giving one name are an error."""
    found: dict[str, SchemeProvider] = {}
    for p in ctx.contributions("schemes"):
        if p.name in found:
            raise CommandRejected(f"two installed modules provide the naming scheme {p.name!r}: uninstall one")
        found[p.name] = p
    return found


def check_settings(ctx: ModuleContext, values: Mapping[str, Any]) -> None:
    """``naming.scheme`` at one level: options go with their scheme, the scheme is installed,
    the options are valid for it."""
    if "scheme" not in values:
        raise CommandRejected("naming.scheme: set the scheme with its options, at the same level")
    found = providers(ctx)
    name = values["scheme"]
    p = found.get(name)
    if p is None:
        raise CommandRejected(
            f"no naming scheme {name!r} is installed (installed: {', '.join(sorted(found))}): install the org "
            "module providing it"
        )
    try:
        p.options.model_validate(dict(values.get("options") or {}))
    except ValidationError as e:
        problems = [f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors()]
        raise CommandRejected(f"options of the naming scheme {name!r}: " + "; ".join(problems)) from None


def edge_requirements(edge: EdgeInfo) -> list[str]:
    """Every member's client gets the naming library, at the client's own version (V3-D3)."""
    if edge.client_name != NICE_CLIENT:
        return []
    return [f"{LIBRARY}=={edge.client_version}"]


module = Module(
    namespace=contract.NAMESPACE,
    version=__version__,  # the lockstep version (V3-D3)
    publisher="platform",
    org_api=">=3,<4",
    description="Naming: entity <-> path for folders, files and native apps' scenes, one scheme per top-level entity (V3-D64)",
    permissions={PERM_READ: {"entity": "viewer", "org": "member"}},  # like entities:read
    settings=[
        SettingsKey(
            contract.scheme_key,
            title="Naming scheme",
            description=(
                "How the folders, files and scene items under a top-level entity are named"
                " (on the org root and top-level entities only)"
            ),
            read=PERM_READ,  # every member: a scheme is not sensitive, and naming needs it
            levels="top_level",
            check=check_settings,
        )
    ],
    extension_points={"schemes": SchemeProvider},
    contributes={"naming.schemes": [DEFAULT_PROVIDER]},
    edge_requirements=edge_requirements,
)


@module.query(contract.schemes, permission=PERM_READ)
def schemes_query(ctx: QueryCtx, params: NoParams) -> list[SchemeInfo]:
    """The installed schemes, with their options' JSON Schema."""
    return [
        SchemeInfo(name=p.name, title=p.title, description=p.description, options_schema=p.options.model_json_schema())
        for p in sorted(providers(ctx.module).values(), key=lambda p: p.name)
    ]

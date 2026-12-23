"""What an app needs from the org (V3-D40): module specs and permission names.

A **module spec** is a requirement string over a module's namespace and its
module version (the ``version`` of ``Module(...)``, which the org publishes in
``GET /info`` ``modules[]``), not a package name and version: ``"tasks"``,
``"tasks>=1.0,<2"``. Apps check them with ``NiceApp.modules_available`` and
declare them, with the permissions their pages need, in their hub data. The
client and the hub read the format from here.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import SpecifierSet
from packaging.version import InvalidVersion, Version

__all__ = ["NAMESPACE_RE", "PERMISSION_RE", "ModuleSpec", "check_permission", "parse_module_spec", "unmet_modules"]

# As the org names them (tgzr.orgs.org: modules.api.NAMESPACE_RE; permissions '<ns>:<action>').
NAMESPACE_RE = re.compile(r"^[a-z][a-z0-9_]{1,40}$")
PERMISSION_RE = re.compile(r"^[a-z][a-z0-9_]*:(\*|[a-z0-9_][a-z0-9_.:-]*)$")


@dataclass(frozen=True)
class ModuleSpec:
    namespace: str
    specifier: SpecifierSet

    def __str__(self) -> str:
        return f"{self.namespace}{self.specifier}" if self.specifier else self.namespace

    def unmet(self, installed: Mapping[str, str]) -> str | None:
        """Why the org's modules (namespace -> module version) do not meet this spec, in
        words; None when they do."""
        version = installed.get(self.namespace)
        if version is None:
            return f"{self} (not installed)"
        if not self.specifier:
            return None
        try:
            ok = self.specifier.contains(Version(version), prereleases=True)
        except InvalidVersion:
            ok = False
        return None if ok else f"{self} (the org has {version})"


def parse_module_spec(text: str) -> ModuleSpec:
    """``"tasks>=1.0,<2"`` -> :class:`ModuleSpec`. Raises ValueError, saying why."""
    try:
        req = Requirement(text)
    except InvalidRequirement as e:
        raise ValueError(f"invalid module spec {text!r}: {e}") from None
    if req.extras or req.marker is not None or req.url:
        raise ValueError(f"invalid module spec {text!r}: only a module namespace and versions, e.g. 'tasks>=1.0'")
    if not NAMESPACE_RE.match(req.name):
        raise ValueError(
            f"invalid module spec {text!r}: {req.name!r} is not a module namespace "
            "(lowercase letters, digits and '_', starting with a letter)"
        )
    return ModuleSpec(req.name, req.specifier)


def unmet_modules(specs: Iterable[str], installed: Mapping[str, str]) -> list[str]:
    """The specs the org's modules do not meet, in words (``"tasks (not installed)"``,
    ``"tasks>=1.0 (the org has 0.9)"``). Raises ValueError on an invalid spec."""
    parsed = [parse_module_spec(s) for s in specs]
    return [why for spec in parsed if (why := spec.unmet(installed)) is not None]


def check_permission(name: str) -> str:
    """``"tasks:write"``: a permission name as modules declare them. Raises ValueError."""
    if not PERMISSION_RE.match(name):
        raise ValueError(f"invalid permission {name!r}: '<module namespace>:<name>', e.g. 'tasks:write'")
    return name

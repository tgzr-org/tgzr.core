"""The example naming scheme ``typed`` (V3-D64): each entity's folder is ``<type>_<code>``
(``shot_SH010``), so siblings of different types may share a code. Files and scenes are
named as by ``default``."""

from __future__ import annotations

from collections.abc import Sequence

from tgzr.libs.naming import DefaultScheme, check_segment
from tgzr.orgs.contract.builtins.entities import EntityRow

from ._version import __version__ as __version__

__all__ = ["TypedScheme"]


class TypedScheme(DefaultScheme):
    name = "typed"

    def segments(self, entity: EntityRow, parents: Sequence[EntityRow]) -> tuple[str, ...]:
        return (check_segment(f"{entity.type}_{entity.code}", f"the folder of {entity.type} {entity.code}"),)

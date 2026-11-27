"""Brandings (D67): the look of an application, chosen among the installed ones.

An application calls :func:`get_branding` instead of naming a branding class.
A branding package declares its :class:`~.base.Branding` subclass in the entry
point group :data:`ENTRY_POINT_GROUP`::

    [project.entry-points."tgzr.libs.nice.branding"]
    acme = "acme_branding:AcmeBranding"

The installed branding with the highest ``branding_weight`` is used; with none
installed, :class:`~.tgzr_branding.TGZRBranding`.
"""

from __future__ import annotations

import functools
import logging
from importlib import metadata

from .base import Branding

__all__ = ["ENTRY_POINT_GROUP", "Branding", "BrandingConflict", "find_branding_class", "get_branding"]

log = logging.getLogger("tgzr.libs.nice.branding")

ENTRY_POINT_GROUP = "tgzr.libs.nice.branding"


class BrandingConflict(Exception):
    """Several installed brandings share the highest weight. No longer raised (V3-D44): the
    first by entry point name is used and the tie is logged; kept for code that catches it."""


def find_branding_class() -> type[Branding]:
    """The installed branding class with the highest weight, without building it.

    An entry point that fails to load, or does not give a :class:`Branding`
    subclass, is logged and skipped. When several share the highest weight, the
    first by entry point name is used and a warning names them all (V3-D44): an
    app never fails to start over its look (an org's branding and one the user
    installed from the hub)."""
    found: list[tuple[str, type[Branding]]] = []
    for ep in metadata.entry_points(group=ENTRY_POINT_GROUP):
        try:
            value = ep.load()
        except Exception:
            log.warning("branding %r (%s) failed to load: skipped", ep.name, ep.value, exc_info=True)
            continue
        if not (isinstance(value, type) and issubclass(value, Branding)):
            log.warning("branding %r (%s) is not a Branding subclass: skipped", ep.name, ep.value)
            continue
        found.append((ep.name, value))
    if not found:
        from .tgzr_branding import TGZRBranding

        return TGZRBranding
    top = max(cls.branding_weight for _, cls in found)
    best = [(name, cls) for name, cls in found if cls.branding_weight == top]
    best.sort(key=lambda item: item[0])
    if len(best) > 1:
        names = ", ".join(f"{name} ({cls.__module__}.{cls.__qualname__})" for name, cls in best)
        log.warning(
            "several brandings have the highest branding_weight (%s): %s; using %r (remove the others, "
            "or give the one to use a higher branding_weight)",
            top,
            names,
            best[0][0],
        )
    return best[0][1]


@functools.cache
def get_branding() -> Branding:
    """The branding of this process: the installed one with the highest weight
    (see :func:`find_branding_class`), built and installed on the first call."""
    return find_branding_class().get()

"""The launcher probe (V3-D60), run by the agent in a ``launchers`` environment::

    python -m tgzr.dcc.core.probe --home <tgzr home> --out <catalog.json>

It loads the ``tgzr.launchers`` entry points of this environment, finds and probes
their installs (DCC probes cached in ``<home>/dcc/``) and writes the catalog. The
agent reads only that JSON: every command it runs comes from code the org resolved.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from .catalog import build_catalog
from .registry import ProbeCache, launchers

__all__ = ["main"]


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m tgzr.dcc.core.probe", description=__doc__)
    p.add_argument("--home", required=True, help="the tgzr home (probe cache in <home>/dcc)")
    p.add_argument("--out", required=True, help="where to write the catalog (JSON)")
    args = p.parse_args(argv)
    found, errors = launchers()
    catalog = build_catalog(found, ProbeCache(Path(args.home)), errors=errors)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(catalog.model_dump_json(indent=1), encoding="utf-8")
    os.replace(tmp, out)
    for error in catalog.errors:
        print(f"tgzr launchers: {error}", file=sys.stderr)
    for entry in catalog.launchers.values():
        for error in entry.errors:
            print(f"tgzr launchers: {entry.name}: {error}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

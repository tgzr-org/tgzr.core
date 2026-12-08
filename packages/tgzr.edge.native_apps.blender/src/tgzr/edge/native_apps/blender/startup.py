"""Run by Blender (``--python``) when Native Apps starts it with an environment (V3-D61).

Native Apps passes this installed file's path: it is never imported. It puts the environment
(``TGZR_NATIVE_APP_SITE``) first on ``sys.path``, processes its ``.pth`` files (editable
packages), then calls the startup hooks the environment's packages declare (entry point group
``tgzr.native_apps.blender.startup``). A failing hook is printed; the others still run.

Then the run's **entry** (``TGZR_NATIVE_APP_ENTRY``, ``package.module:function``), when it has
one, is called without arguments: in the background (``-b``) at once, and Blender exits with
its code; with a window, once the window is up, and Blender stays open. Its code is what it
returns (None or True: 0, False: 1, an int), its ``SystemExit`` code, or 1 after an exception
(printed). It may write its result to the file named by ``TGZR_RUN_RESULT``.

Blender's own Python runs it: standard library only, and Python 3.10 syntax at most (ruff
checks it with that target).
"""

from __future__ import annotations

import importlib
import os
import site as _site
import sys
import traceback
from typing import Any

GROUP = "tgzr.native_apps.blender.startup"
SITE_VAR = "TGZR_NATIVE_APP_SITE"
EDITABLE_VAR = "TGZR_NATIVE_APP_EDITABLE"  # name=folder entries, separated by os.pathsep
ENTRY_VAR = "TGZR_NATIVE_APP_ENTRY"  # package.module:function


def add_environment(folder: str) -> None:
    """The environment first on ``sys.path``; its ``.pth`` files processed (``addsitedir``
    does not add a folder already there, and appends the paths the files add)."""
    if folder not in sys.path:
        sys.path.insert(0, folder)
    _site.addsitedir(folder)


def editable_packages() -> list[str]:
    return [e for e in os.environ.get(EDITABLE_VAR, "").split(os.pathsep) if e]


def run_hooks() -> list[str]:
    """Calls each startup hook; returns the names of those that ran."""
    from importlib.metadata import entry_points

    ran: list[str] = []
    for ep in sorted(entry_points(group=GROUP), key=lambda e: e.name):
        try:
            ep.load()()
        except Exception:  # noqa: BLE001 - one hook never stops the others, nor Blender
            print(f"TGZR: the startup hook {ep.name} ({ep.value}) failed:", file=sys.stderr)
            traceback.print_exc()
            continue
        ran.append(ep.name)
    return ran


def _code(value: Any) -> int:
    if value is None or value is True:
        return 0
    if value is False:
        return 1
    return value if isinstance(value, int) else 1


def call_entry(entry: str) -> int:
    """Calls ``entry`` without arguments; returns its exit code (see the module's documentation)."""
    print(f"TGZR: running the entry {entry}")
    sys.stdout.flush()
    try:
        module, _, attr = entry.partition(":")
        obj: Any = importlib.import_module(module)
        for part in attr.split("."):
            obj = getattr(obj, part)
        code = _code(obj())
    except SystemExit as e:
        if isinstance(e.code, str):
            print(e.code, file=sys.stderr)
        code = _code(e.code) if not isinstance(e.code, str) else 1
    except Exception:  # noqa: BLE001 - the entry's failure, not Blender's
        traceback.print_exc()
        code = 1
    print(f"TGZR: the entry {entry} ended with exit code {code}")
    sys.stdout.flush()
    sys.stderr.flush()
    return code


def start_entry(entry: str) -> None:
    """In the background: call it, then exit with its code. With a window: once the window is up."""
    import bpy  # pyright: ignore[reportMissingImports]

    if bpy.app.background:
        sys.exit(call_entry(entry))

    def later() -> None:
        call_entry(entry)

    bpy.app.timers.register(later, first_interval=0.1)


def main() -> list[str]:
    folder = os.environ.get(SITE_VAR, "")
    if folder:
        add_environment(folder)
    editable = editable_packages()
    if editable:
        print(f"TGZR: editable packages (this computer only): {', '.join(editable)}")
    ran = run_hooks()
    print(
        f"TGZR: {os.environ.get('TGZR_NATIVE_APP', 'app')} started in {os.environ.get('TGZR_CONTEXT', '?')}; "
        f"startup hooks: {', '.join(ran) or 'none'}"
    )
    entry = os.environ.get(ENTRY_VAR, "")
    if entry:
        start_entry(entry)
    return ran


if __name__ == "__main__":
    main()

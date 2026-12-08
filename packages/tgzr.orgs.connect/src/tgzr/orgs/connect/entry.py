"""Entry points run by the agent: ``tgzr run --entry package.module:function`` (V3-D52).

The agent starts a process with ``TGZR_RUN_RESULT`` (a path the entry may write
its result to) and ``TGZR_RUN_STATUS`` (where the runner writes the exit code and
the end time, so they survive an agent restart). The entry is called with the
process's context, which has ``session``, ``entity`` and ``lock_hash`` in every
profile:

* inside a DCC, the ``tgzr.dcc.core`` runtime (``runtime.ctx`` is the ``DccContext``);
* in the ``python`` and ``farm:`` profiles, :data:`tgzr.orgs.connect.script.current`::

      python -m tgzr.orgs.connect.entry --entry studio.batch:run [args...]

It returns an exit code (``None`` is 0); an exception gives 1 and its traceback
in the output.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
import traceback
from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

__all__ = ["RESULT_VAR", "STATUS_VAR", "call_entry", "load_entry", "main", "write_status"]

RESULT_VAR = "TGZR_RUN_RESULT"
STATUS_VAR = "TGZR_RUN_STATUS"


def load_entry(entry: str) -> Callable[[Any], Any]:
    """The function named ``package.module:function`` (``function`` may be dotted)."""
    module, sep, attr = entry.partition(":")
    if not sep or not module or not attr:
        raise ValueError(f"entry {entry!r}: expected 'package.module:function'")
    obj: Any = importlib.import_module(module)
    for part in attr.split("."):
        obj = getattr(obj, part)
    if not callable(obj):
        raise TypeError(f"entry {entry!r} is not callable")
    return obj


def write_status(path: str | os.PathLike[str] | None, exit_code: int) -> None:
    """Write the run's end (exit code, time) where the agent reads it; never fails."""
    if not path:
        return
    try:
        Path(path).write_text(
            json.dumps({"exit_code": exit_code, "ended_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}),
            encoding="utf-8",
        )
    except OSError as e:
        print(f"tgzr: could not write the run status to {path}: {e}", file=sys.stderr)


def _code(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, bool):
        return int(not value)  # True: success
    if isinstance(value, int):
        return value
    return 1


def call_entry(entry: str, context: Any, *, status: str | os.PathLike[str] | None = None) -> int:
    """Import ``entry``, call it with ``context`` and return its exit code: what it
    returns (``None`` is 0), its ``SystemExit`` code, or 1 after printing the
    traceback of an exception. The code is written to ``status`` too."""
    try:
        code = _code(load_entry(entry)(context))
    except SystemExit as e:
        code = _code(e.code) if not isinstance(e.code, str) else 1
        if isinstance(e.code, str):
            print(e.code, file=sys.stderr)
    except BaseException:  # noqa: BLE001 - reported as the run's failure
        traceback.print_exc()
        sys.stderr.flush()
        code = 1
    sys.stdout.flush()
    write_status(status, code)
    return code


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m tgzr.orgs.connect.entry --entry package.module:function [args...]``"""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) < 2 or args[0] != "--entry":
        print("usage: python -m tgzr.orgs.connect.entry --entry package.module:function [args...]", file=sys.stderr)
        return 2
    entry = args[1]
    sys.argv = [entry, *args[2:]]
    from tgzr.orgs.connect.script import current  # the module's own instance, as the entry imports it

    return call_entry(entry, current, status=os.environ.get(STATUS_VAR))


if __name__ == "__main__":
    sys.exit(main())

"""Entry points for the background run tests (V3-D52), run by tgzr.orgs.connect.entry."""

from __future__ import annotations

import json
import os
import sys
import time


def report(context) -> int:
    print("working on", context.lock_hash)
    with open(context.result_path, "w") as f:
        json.dump({"lock_hash": context.lock_hash, "argv": sys.argv[1:], "entity": os.environ["TGZR_CONTEXT"]}, f)
    return 0


def boom(context) -> int:
    raise RuntimeError("the render failed")


def slow(context) -> int:
    time.sleep(float(os.environ.get("AGENT_ENTRY_SLEEP", "1.5")))
    return 7

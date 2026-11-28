"""Entry points for the DCC entry tests (V3-D52)."""

from __future__ import annotations

import json


def batch(runtime) -> int:
    with open(runtime.result_path, "w") as f:
        json.dump({"entity": runtime.entity.id, "lock_hash": runtime.lock_hash}, f)
    return 5


def boom(runtime) -> int:
    raise ValueError("no scene")

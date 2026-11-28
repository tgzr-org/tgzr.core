"""Entry points for test_entry (V3-D52)."""

from __future__ import annotations

import json
import os
import sys


def ok(context):
    return None


def seven(context):
    return 7


def boom(context):
    raise RuntimeError("boom on purpose")


def quits(context):
    sys.exit(3)


def writes(context):
    with open(os.environ["TGZR_RUN_RESULT"], "w") as f:
        json.dump({"lock_hash": context.lock_hash, "argv": sys.argv[1:]}, f)


class Nested:
    @staticmethod
    def run(context):
        return 4


not_callable = 1

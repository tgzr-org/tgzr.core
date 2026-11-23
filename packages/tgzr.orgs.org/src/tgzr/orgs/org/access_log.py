"""The org's access log: uvicorn's, without the successful health checks.

Docker (and CapRover) poll ``GET /health``; logging each answer buries the
useful lines. A failing health check (status 400 and up) is still logged.
"""

from __future__ import annotations

import copy
import logging
from typing import Any

QUIET_PATHS = ("/health",)


class QuietHealthChecks(logging.Filter):
    """Drops ``uvicorn.access`` records of successful requests to :data:`QUIET_PATHS`."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        # uvicorn's access record: (client, method, path with query, http version, status)
        if not isinstance(args, tuple) or len(args) != 5:
            return True
        path, status = str(args[2]).split("?", 1)[0], args[4]
        return not (path in QUIET_PATHS and isinstance(status, int) and status < 400)


def log_config() -> dict[str, Any]:
    """uvicorn's default logging config, with :class:`QuietHealthChecks` on its access log."""
    from uvicorn.config import LOGGING_CONFIG

    config = copy.deepcopy(LOGGING_CONFIG)
    config.setdefault("filters", {})["quiet_health_checks"] = {"()": QuietHealthChecks}
    config["handlers"]["access"].setdefault("filters", []).append("quiet_health_checks")
    return config

"""The access log drops successful health checks and keeps everything else."""

from __future__ import annotations

import logging
import logging.config

import pytest
from tgzr.orgs.org.access_log import QuietHealthChecks, log_config


def _access(path: str, status: int) -> logging.LogRecord:
    return logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:49800", "GET", path, "1.1", status),
        None,
    )


@pytest.mark.parametrize(
    ("path", "status", "kept"),
    [
        ("/health", 200, False),
        ("/health?probe=1", 200, False),
        ("/health", 503, True),  # a failing check stays visible
        ("/info", 200, True),
        ("/healthz", 200, True),
    ],
)
def test_successful_health_checks_are_dropped(path, status, kept):
    assert QuietHealthChecks().filter(_access(path, status)) is kept


def test_other_records_are_kept():
    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, "plain message", None, None)
    assert QuietHealthChecks().filter(record)


def test_uvicorn_config_filters_its_access_handler(caplog):
    config = log_config()
    assert "quiet_health_checks" in config["handlers"]["access"]["filters"]
    logging.config.dictConfig(config)
    handler = next(h for h in logging.getLogger("uvicorn.access").handlers)
    assert not handler.filter(_access("/health", 200))
    assert handler.filter(_access("/members", 200))

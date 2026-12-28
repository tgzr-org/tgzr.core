"""Root conftest: tests always run from the repository root (repo-layout.md).

Every package keeps its own ``tests/`` folder, without ``__init__.py``. Pytest
imports test files in importlib mode, so equal file names in two packages do not
clash. Helper modules next to the tests (``pm_wheels.py``...) are imported by
plain name: each package's ``tests/`` folder is put on ``sys.path`` here, and
``tools/tests/test_repo.py`` checks that helper names are unique across packages.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent

for _tests in sorted(_ROOT.glob("packages/*/tests")):
    if str(_tests) not in sys.path:
        sys.path.append(str(_tests))


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _restore_popped_modules():
    """NiceGUI's user-simulation teardown pops the modules defining page routes and
    all their parents (``tgzr``, ``tgzr.edge``...) from ``sys.modules``. Later tests
    then import a second copy, and ``monkeypatch.setattr("tgzr.orgs....")`` fails.
    Put back every module that was imported before the test."""
    before = dict(sys.modules)
    yield
    for name, mod in before.items():
        if name not in sys.modules:
            sys.modules[name] = mod


@pytest.fixture(autouse=True)
def _restore_log_level():
    """An agent started in a test sets the level of the ``tgzr`` logger, for its whole process
    (``log_to_file``): later tests that read INFO records would find none."""
    logger = logging.getLogger("tgzr")
    level = logger.level
    yield
    logger.setLevel(level)

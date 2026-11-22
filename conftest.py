"""Root conftest: tests always run from the repository root (repo-layout.md).

Every package keeps its own ``tests/`` folder, without ``__init__.py``. Pytest
imports test files in importlib mode, so equal file names in two packages do not
clash. Helper modules next to the tests (``pm_wheels.py``...) are imported by
plain name: each package's ``tests/`` folder is put on ``sys.path`` here, and
``tools/tests/test_repo.py`` checks that helper names are unique across packages.
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent

for _tests in sorted(_ROOT.glob("packages/*/tests")):
    if str(_tests) not in sys.path:
        sys.path.append(str(_tests))

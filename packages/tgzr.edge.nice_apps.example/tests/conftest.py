"""The host these app tests need, tgzr.edge.nice_client, joins tgzr.core in M5.

Until then the tests are skipped rather than failing (milestones.md, M0 handoff).
"""

import pytest

pytest.importorskip("tgzr.edge.nice_client", reason="tgzr.edge.nice_client is ported in M5")

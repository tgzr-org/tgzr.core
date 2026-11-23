"""The agent reads the header compile_lock writes (org side, tgzr.libs.package_management)."""

from tgzr.edge.agent.policy import lock_indexes
from tgzr.libs.package_management.resolve import LockFile  # noqa: F401  (the format's owner)

HEADER = """# tgzr-lock 1
# spec-hash: abc
# target: 3.12 x86_64-pc-windows-msvc
# indexes: https://pypi.org/simple https://pkgs.studio.test/simple
# provided: numpy==1.26.4
# uv-version: 0.13.9
six==1.16.0 \
    --hash=sha256:00
"""


def test_agent_reads_the_compile_lock_header():
    assert [i.url for i in lock_indexes(HEADER)] == ["https://pypi.org/simple", "https://pkgs.studio.test/simple"]

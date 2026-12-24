import re

from tgzr.edge.agent import host_target


def test_host_target_carries_the_python_version_and_platform():
    # A target names both: the Python minor version and uv's platform.
    t = host_target()
    assert re.fullmatch(r"3\.\d+", t["python_version"])
    assert t["python_platform"]

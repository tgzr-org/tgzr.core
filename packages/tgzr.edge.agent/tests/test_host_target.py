import re

from tgzr.edge.agent import host_target


def test_host_target_carries_both_fields_the_org_requires():
    # environments.context refuses a target without python_version ("target.python_version: Field required").
    t = host_target()
    assert re.fullmatch(r"3\.\d+", t["python_version"])
    assert t["python_platform"]

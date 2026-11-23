"""The agent skills this package ships (src/tgzr/edge/nice_apps/orgs_connections/agent_skills/).

Checks each skill's frontmatter and links, and that every ``tgzr`` import in
its ``python`` code blocks resolves against the installed code.
"""

from tgzr.tools.devops import check_distribution


def test_agent_skills():
    assert check_distribution("tgzr.edge.nice_apps.orgs_connections") == {}

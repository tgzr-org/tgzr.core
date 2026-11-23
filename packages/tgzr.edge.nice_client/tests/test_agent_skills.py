"""The agent skills this package ships (src/tgzr/edge/nice_client/agent_skills/):
frontmatter, links, and every ``tgzr`` import of their python blocks resolves."""

from tgzr.tools.devops import check_distribution


def test_agent_skills():
    assert check_distribution("tgzr.edge.nice_client") == {}

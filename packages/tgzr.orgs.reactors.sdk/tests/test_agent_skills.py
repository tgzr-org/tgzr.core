"""The agent skills this package ships (src/tgzr/orgs/reactors/sdk/agent_skills/).

Checks each skill's frontmatter and links, and that every ``tgzr`` import in
its ``python`` code blocks resolves against the installed code: renaming or
removing an API a skill shows fails here. Update the skill with the change.
"""

from tgzr.tools.devops import check_distribution


def test_agent_skills():
    assert check_distribution("tgzr.orgs.reactors.sdk") == {}

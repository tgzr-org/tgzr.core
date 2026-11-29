"""``tgzr.orgs.connect.script``: the context a script gets from the agent (V3-D54), and on a
farm node the job's token (V3-D33, V3-D56)."""

from __future__ import annotations

import pytest
from tgzr.orgs.connect.script import ScriptContext
from tgzr.orgs.connect.tokens import StaticToken


def test_on_a_farm_node_the_session_acts_with_the_job_token():
    ctx = ScriptContext.from_env(
        {"TGZR_ORG": "https://org.test", "TGZR_CONTEXT": "e1", "TGZR_JOB_ID": "job-1", "TGZR_JOB_TOKEN": "jwt"}
    )
    assert ctx.job_id == "job-1"
    session = ctx.session
    assert isinstance(session.tokens, StaticToken) and session.tokens.access_token() == "jwt"


def test_without_the_agent_or_a_job_token_there_is_no_session():
    ctx = ScriptContext.from_env({"TGZR_ORG": "https://org.test"})
    assert ctx.job_id == ""
    with pytest.raises(RuntimeError, match="not started by the TGZR agent"):
        _ = ctx.session

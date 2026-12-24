"""``tgzr.orgs.connect.script``: the context a process gets from the agent (V3-D54)."""

from __future__ import annotations

import pytest
from tgzr.orgs.connect.agent import AgentTokens
from tgzr.orgs.connect.script import ScriptContext


def test_started_by_the_agent_the_session_acts_with_the_brokers_tokens():
    ctx = ScriptContext.from_env(
        {
            "TGZR_ORG": "https://org.test",
            "TGZR_CONTEXT": "e1",
            "TGZR_AGENT_URL": "http://127.0.0.1:1",
            "TGZR_AGENT_SECRET": "s",
        }
    )
    assert ctx.started_by_agent and ctx.entity is not None and ctx.entity.id == "e1"
    assert isinstance(ctx.session.tokens, AgentTokens)


def test_without_the_agent_there_is_no_session():
    ctx = ScriptContext.from_env({"TGZR_ORG": "https://org.test"})
    with pytest.raises(RuntimeError, match="not started by the TGZR agent"):
        _ = ctx.session

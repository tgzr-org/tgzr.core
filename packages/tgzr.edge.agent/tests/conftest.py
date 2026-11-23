"""Fixtures of the agent's tests: no real keyring, a home in tmp_path, a fake org."""

from __future__ import annotations

import keyring
import pytest
from agent_fakes import FakeBuilder, FakeOrg, MemoryKeyring
from tgzr.edge.agent import Agent, TokenBroker
from tgzr.orgs.connect import MemoryTokenStore, Tokens


@pytest.fixture(autouse=True)
def memory_keyring():
    before = keyring.get_keyring()
    backend = MemoryKeyring()
    keyring.set_keyring(backend)
    yield backend
    keyring.set_keyring(before)


@pytest.fixture
def fake_org():
    org = FakeOrg()
    yield org
    org.stop()


@pytest.fixture
def builder():
    return FakeBuilder()


@pytest.fixture
def agent(tmp_path, fake_org, builder):
    store = MemoryTokenStore()
    store.save(fake_org.url, Tokens(access_token="tok", expires_at=9e12, refresh_token="r"))
    broker = TokenBroker(tmp_path / "home" / "agent" / "locks", store=store)
    return Agent(tmp_path / "home", broker=broker, builder=builder, url="http://127.0.0.1:1")

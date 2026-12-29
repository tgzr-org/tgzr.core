"""``tgzr.orgs.connect.script``: the context a process gets from the agent (V3-D54)."""

from __future__ import annotations

from abc import abstractmethod
from importlib.metadata import EntryPoint

import pytest
from tgzr.libs.services import Provide, Service, ServiceMissing, ServicePackage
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


class Greeting(Service):
    @abstractmethod
    def hello(self) -> str: ...


class InApp(Greeting):
    def hello(self) -> str:
        return f"app {self.provider.context.entity.id}"


class InScript(Greeting):
    def hello(self) -> str:
        return "script"


APP = ServicePackage("greet_app", provides=(Provide(Greeting, InApp),), runtimes=("app",))
SCRIPT = ServicePackage("greet_script", provides=(Provide(Greeting, InScript),), runtimes=("script",))


@pytest.fixture
def installed(monkeypatch) -> list[str]:
    """The service packages installed in the environment; gives the names looked up."""
    looked_up: list[str] = []

    def entry_points(*, group: str) -> list[EntryPoint]:
        looked_up.append(group)
        return [EntryPoint(name, f"{__name__}:{name.upper()}", group) for name in ("app", "script")]

    monkeypatch.setattr("tgzr.libs.services.entry_points", entry_points)
    return looked_up


def test_the_services_installed_are_given_with_nothing_to_set(installed, monkeypatch):
    monkeypatch.delenv("TGZR_NATIVE_APP", raising=False)
    ctx = ScriptContext.from_env({"TGZR_CONTEXT": "e1"})
    assert installed == []  # nothing is looked up before the first call
    assert ctx.service(Greeting).hello() == "script"
    monkeypatch.setenv("TGZR_NATIVE_APP", "blender")  # set by Native Apps in every run
    in_app = ScriptContext.from_env({"TGZR_CONTEXT": "e1"})
    assert in_app.service(Greeting).hello() == "app e1"
    assert in_app.service(Greeting) is in_app.service(Greeting) and len(installed) == 2


def test_a_service_no_installed_package_provides_is_missing(installed):
    class Other(Service): ...

    with pytest.raises(ServiceMissing, match="no loaded service package provides it"):
        ScriptContext.from_env({}).service(Other)

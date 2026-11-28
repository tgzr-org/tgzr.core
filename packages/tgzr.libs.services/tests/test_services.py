"""tgzr.libs.services: resolution rules, the registry, service packages (V3-D48)."""

from __future__ import annotations

import subprocess
import sys
from importlib.metadata import EntryPoint

import pytest
from services_samples import AcmeTickets, Board, DefaultTickets, TicketBoard, Tickets
from tgzr.libs.services import (
    PackageContext,
    PackageProvider,
    Provide,
    Provision,
    ServiceConflict,
    ServiceMissing,
    ServiceNotReady,
    ServicePackage,
    ServicePriority,
    ServiceRef,
    ServiceRegistry,
    load_service_packages,
    provisions_of,
    resolve,
)

D, P = ServicePriority.DEFAULT, ServicePriority.PROD


def _p(provider: str, contract, impl, priority=P) -> Provision:
    return Provision(provider, contract, impl, priority)


def test_the_highest_priority_wins():
    r = resolve(["base", "acme"], [_p("base", Tickets, DefaultTickets, D), _p("acme", Tickets, AcmeTickets)], {})
    assert r.bindings[Tickets].app == "acme" and r.refused == {}


def test_a_tie_refuses_the_consumers_and_names_both_providers():
    r = resolve(
        ["a", "b", "user"],
        [_p("a", Tickets, DefaultTickets), _p("b", Tickets, AcmeTickets)],
        {"user": [Tickets]},
    )
    assert r.refused == {
        "user": "requires the service services_samples.Tickets: conflict between "
        "a (DefaultTickets), b (AcmeTickets) at priority PROD"
    }
    assert r.order == ["a", "b"]


def test_a_missing_provider_refuses_in_cascade_and_names_the_kind():
    r = resolve(
        ["board", "viewer"],
        [_p("board", Board, TicketBoard)],
        {"board": [Tickets], "viewer": [Board]},
        kind="plugin",
    )
    assert r.refused["board"] == "requires the service services_samples.Tickets: no plugin provides it"
    assert r.refused["viewer"] == "requires the service services_samples.Board: no plugin provides it"


def test_cycles_are_refused():
    r = resolve(
        ["a", "b"],
        [_p("a", Tickets, DefaultTickets), _p("b", Board, TicketBoard)],
        {"a": [Board], "b": [Tickets]},
    )
    assert set(r.refused) == {"a", "b"} and all("cycle" in why for why in r.refused.values())


def test_providers_come_first_otherwise_load_order():
    r = resolve(["user", "other", "board"], [_p("board", Board, TicketBoard)], {"user": [Board]})
    assert r.order == ["other", "board", "user"]


def test_fixed_contracts_need_no_provider():
    assert resolve(["user"], [], {"user": [Tickets]}, fixed=[Tickets]).refused == {}


def test_the_registry_builds_once_with_the_provider_when_ready():
    reg = ServiceRegistry(kind="app")
    provider = PackageProvider(ServicePackage("acme"), PackageContext(lambda: None, lambda: None))
    reg.resolve({"acme": provider}, [_p("acme", Board, TicketBoard)], {})
    with pytest.raises(ServiceNotReady, match="'acme' is not set up yet"):
        reg.get(Board)
    reg.set_ready("acme")
    board = reg.get(Board)
    assert board is reg.get(Board) and board.title() == "board of acme"
    assert board.provider is provider and board.app is provider  # self.app kept for D65 code
    reg.set_ready("acme", False)  # setup failed: the instance is dropped
    reg.set_ready("acme")
    assert reg.get(Board) is not board


def test_the_registry_says_what_is_missing_or_conflicting():
    reg = ServiceRegistry(kind="app")
    reg.resolve({"a": object(), "b": object()}, [_p("a", Tickets, DefaultTickets), _p("b", Tickets, AcmeTickets)], {})
    with pytest.raises(ServiceConflict, match=r"provided by \['a', 'b'\] at priority PROD"):
        reg.get(Tickets)
    with pytest.raises(ServiceMissing, match="no loaded app provides it"):
        reg.get(Board)


def test_overrides_replace_any_provider_and_are_checked():
    fake = DefaultTickets(None)
    reg = ServiceRegistry({Tickets: fake})
    reg.resolve({}, [], {"user": [Tickets]})
    assert reg.get(Tickets) is fake
    with pytest.raises(TypeError, match="is not a services_samples.Board"):
        ServiceRegistry({Board: fake})  # type: ignore[dict-item]


def test_a_rebinding_rebuilds_the_implementation():
    reg = ServiceRegistry()
    providers = {"base": object(), "acme": object()}
    reg.resolve({"base": providers["base"]}, [_p("base", Tickets, DefaultTickets, D)], {})
    reg.set_ready("base")
    assert reg.get(Tickets).count() == 1
    reg.resolve(providers, [_p("base", Tickets, DefaultTickets, D), _p("acme", Tickets, AcmeTickets)], {})
    reg.set_ready("acme")
    assert reg.get(Tickets).count() == 2


def test_service_ref_asks_its_lookup():
    ref = ServiceRef("owner", Tickets, lambda c: DefaultTickets(None))
    assert ref.get().count() == 1 and "services_samples.Tickets" in repr(ref)


def test_declarations_are_checked():
    with pytest.raises(TypeError, match=r"plugin 'x': .* is abstract"):
        provisions_of("x", [Provide(Tickets, Tickets)], who="plugin 'x'")
    with pytest.raises(ValueError, match="provided twice"):
        provisions_of("x", [Provide(Tickets, DefaultTickets), Provide(Tickets, AcmeTickets)])
    with pytest.raises(TypeError, match="Provide"):
        provisions_of("x", [Tickets])  # type: ignore[list-item]


def _ep(name: str, attr: str) -> EntryPoint:
    return EntryPoint(name, f"services_samples:{attr}", "tgzr.edge.services")


def test_service_packages_load_and_failures_are_contained():
    found = load_service_packages(
        eps=[
            _ep("acme", "package"),
            _ep("bad", "not_a_package"),
            _ep("gone", "nothing_here"),
            _ep("twin", "twin"),
            _ep("abstract", "abstract"),
        ]
    )
    assert [p.name for p in found.packages] == ["acme"]
    assert found.refused["bad"].startswith("not a ServicePackage")
    assert found.refused["gone"].startswith("import failed: AttributeError")
    assert found.refused["twin"] == "the service package name 'acme' is already used"
    assert "service package 'abstract': Tickets is abstract" in found.refused["abstract"]


def test_a_package_context_reads_the_runtime_when_asked():
    state = {"entity": "SH010"}
    ctx = PackageContext(lambda: "session", lambda: state["entity"])
    state["entity"] = "SH020"
    assert ctx.session == "session" and ctx.entity == "SH020"


def test_it_imports_with_the_standard_library_only():
    code = (
        "import sys, tgzr.libs.services\nassert not [m for m in ('pydantic', 'httpx', 'nicegui') if m in sys.modules]"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr

"""Services in a DCC (V3-D48): plugins, the integration's defaults, service packages."""

from __future__ import annotations

from importlib.metadata import EntryPoint

import dcc_service_fakes as fakes
import pytest
from tgzr.dcc.core import DccContext, EntityRef
from tgzr.dcc.core.plugins import load_plugins
from tgzr.libs.services import ServiceMissing


def _ep(name: str, attr: str) -> EntryPoint:
    return EntryPoint(name=name, value=f"dcc_service_fakes:{attr}", group="tgzr.dcc.fakedcc.plugins")


def _ctx() -> DccContext:
    return DccContext(dcc="fakedcc", org="http://org.test", entity=EntityRef("sh", path="PX / SH010"), lock_hash="h")


@pytest.fixture(autouse=True)
def _order():
    fakes.ORDER.clear()


def _load(ctx: DccContext, *eps: EntryPoint, **kw):
    records = load_plugins("g", ctx, eps=list(eps), enabled=set(), integration="tgzr.dcc.fakedcc", **kw)
    return records, {r.name: r for r in records}


def test_providers_register_before_consumers_whatever_their_names():
    ctx = _ctx()
    _, by = _load(ctx, _ep("a_consumer", "AConsumer"), _ep("z_provider", "ZProvider"))
    assert fakes.ORDER == ["z_provider", "a_consumer"]
    assert by["a_consumer"].state == "loaded"
    assert by["a_consumer"].plugin.seen == "studio:SH010 by z_provider"  # type: ignore[union-attr]
    assert ctx.service(fakes.Naming).shot("x") == "studio:x by z_provider"


def test_a_plugin_requiring_a_missing_contract_is_refused_with_its_reason():
    _, by = _load(_ctx(), _ep("needs_missing", "NeedsMissing"))
    assert by["needs_missing"].state == "refused"
    assert by["needs_missing"].reason == "requires the service dcc_service_fakes.Missing: no plugin provides it"
    assert fakes.ORDER == []


def test_two_providers_at_the_same_priority_refuse_the_consumers_and_name_both():
    _, by = _load(_ctx(), _ep("a_consumer", "AConsumer"), _ep("z_provider", "ZProvider"), _ep("rival", "RivalProvider"))
    reason = by["a_consumer"].reason
    assert by["a_consumer"].state == "refused"
    assert "conflict between" in reason and "z_provider (StudioNaming)" in reason and "rival (OtherNaming)" in reason
    assert by["z_provider"].state == by["rival"].state == "loaded"  # providers keep working


def test_a_prod_provider_replaces_the_integrations_default():
    ctx = _ctx()
    _load(ctx, _ep("a_consumer", "AConsumer"), defaults=fakes.DEFAULTS)
    assert ctx.service(fakes.Naming).shot("x") == "x"  # the integration's DEFAULT
    ctx = _ctx()
    _, by = _load(ctx, _ep("a_consumer", "AConsumer"), _ep("z_provider", "ZProvider"), defaults=fakes.DEFAULTS)
    assert by["a_consumer"].plugin.seen == "studio:SH010 by z_provider"  # type: ignore[union-attr]


def test_a_service_package_is_bound_with_a_narrow_context():
    ctx = _ctx()
    _, by = _load(ctx, _ep("greeter_user", "GreeterUser"), packages=[fakes.GREETINGS])
    assert by["greeter_user"].plugin.seen == "hello from greetings in PX / SH010"  # type: ignore[union-attr]
    provider = ctx.service(fakes.Greeter).provider
    assert not hasattr(provider.context, "menu")  # only session and entity, whatever the runtime


def test_invalid_declarations_are_refused():
    class Broken(fakes.ZProvider):
        name = "broken_decl"
        provides = (fakes.Naming,)  # type: ignore[assignment] - not a Provide

    fakes.Broken = Broken  # type: ignore[attr-defined]
    _, by = _load(_ctx(), _ep("broken_decl", "Broken"))
    assert by["broken_decl"].state == "refused" and "Provide(...)" in by["broken_decl"].reason


def test_service_before_loading_says_so():
    with pytest.raises(ServiceMissing, match="not loaded yet"):
        _ctx().service(fakes.Naming)

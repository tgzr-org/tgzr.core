"""PluginManager, with entry points that are not installed."""

from __future__ import annotations

import gc
import json
from importlib.metadata import EntryPoint
from typing import TypeVar

import pytest
from pm_plugin_samples import Exporter, NamedExporter, PngExporter
from tgzr.libs.package_management.plugin_manager import (
    AmbiguousPlugin,
    BrokenStage,
    PluginLoadError,
    PluginManager,
    PluginManagerRegistry,
    PluginNotFound,
    PluginRefused,
    distributions_providing,
)

GROUP = "tests.exporters"


def _ep(name: str, attr: str, module: str = "pm_plugin_samples") -> EntryPoint:
    return EntryPoint(name, f"{module}:{attr}", GROUP)


class Exporters(PluginManager[Exporter]):
    EP_GROUP = GROUP

    def validate(self, plugin: Exporter) -> None:
        if isinstance(plugin, NamedExporter) and plugin.api != 1:
            raise PluginRefused(f"supports API {plugin.api}, this host provides 1")


def test_every_entry_point_form():
    pm = Exporters([_ep("a", "instance"), _ep("b", "PngExporter"), _ep("c", "several"), _ep("d", "factory")])
    names = [p.plugin_name() for p in pm.get_plugins()]
    # PngExporter from two entry points: the second is a duplicate name.
    [dup] = pm.get_broken_plugins()
    assert dup.stage is BrokenStage.VALIDATE and dup.origin.entry_point == "c = pm_plugin_samples:several"
    assert (
        dup.reason
        == "plugin name 'pm_plugin_samples.PngExporter' already provided by b = pm_plugin_samples:PngExporter"
    )
    assert names == ["instance", "pm_plugin_samples.PngExporter", "one", "two", "made"]


def test_origin_is_attached_to_every_plugin_even_frozen_ones():
    pm = Exporters([_ep("a", "instance"), _ep("d", "factory")])
    origins = {p.plugin_name(): p.plugin_origin for p in pm.get_plugins()}
    assert origins["instance"].entry_point == "a = pm_plugin_samples:instance"
    assert origins["made"].group == GROUP
    assert origins["made"].distribution is None  # not installed


def test_broken_plugins_never_stop_the_others():
    pm = Exporters(
        [
            _ep("a_good", "instance"),
            _ep("b_missing", "x", module="tests.no_such_module"),
            _ep("c_attr", "no_such_attr"),
            _ep("d_class", "wrong_class"),
            _ep("e_value", "wrong_value"),
            _ep("f_raises", "failing_factory"),
            _ep("g_nested", "factory_of_factory"),
            _ep("h_args", "NeedsArgs"),
            _ep("i_future", "future"),
        ]
    )
    assert [p.plugin_name() for p in pm.get_plugins()] == ["instance"]
    broken = {b.origin.entry_point.split(" ")[0]: b for b in pm.get_broken_plugins()}
    assert broken["b_missing"].stage is BrokenStage.LOAD
    assert broken["b_missing"].reason.startswith("ModuleNotFoundError")
    assert broken["c_attr"].stage is BrokenStage.LOAD
    assert broken["d_class"].reason == "TypeError: NotAnExporter is not a Exporter subclass"
    assert broken["e_value"].reason.startswith("TypeError: expected a Exporter")
    assert broken["f_raises"].reason == "RuntimeError: calling 'failing_factory' failed: RuntimeError: boom"
    assert isinstance(broken["f_raises"].error.__cause__, RuntimeError)
    assert broken["g_nested"].stage is BrokenStage.RESOLVE  # a callable may not return a callable
    assert broken["h_args"].stage is BrokenStage.RESOLVE
    assert broken["i_future"].stage is BrokenStage.VALIDATE
    assert broken["i_future"].reason == "supports API 2, this host provides 1"
    assert broken["i_future"].plugin_name == "future"


def test_validation_refuses_one_plugin_of_a_list_and_keeps_the_rest():
    pm = Exporters([_ep("a", "mixed_list")])
    assert [p.plugin_name() for p in pm.get_plugins()] == ["good_in_mixed"]
    assert [b.plugin_name for b in pm.get_broken_plugins()] == ["future_in_mixed"]


def test_a_refused_plugin_does_not_claim_its_name():
    class LowApi(Exporters):
        def validate(self, plugin):
            if plugin.plugin_name() == "one" and plugin.plugin_origin.entry_point.startswith("a"):
                raise PluginRefused("no")

    pm = LowApi([_ep("a", "several"), _ep("b", "duplicate")])
    assert "one" in [p.plugin_name() for p in pm.get_plugins()]
    assert pm.get_plugin("one").plugin_origin.entry_point.startswith("b")


def test_strict_raises_with_every_failure():
    class Strict(Exporters):
        strict = True

    pm = Strict([_ep("a", "instance"), _ep("b", "future"), _ep("c", "wrong_value")])
    with pytest.raises(PluginLoadError) as info:
        pm.get_plugins()
    assert [b.origin.entry_point[0] for b in info.value.broken] == ["b", "c"]
    assert "2 broken 'tests.exporters' plugin(s)" in str(info.value)


def test_lookups():
    pm = Exporters([_ep("a", "instance"), _ep("b", "PngExporter")])
    assert pm.get_plugin("instance").plugin_name() == "instance"
    with pytest.raises(PluginNotFound):
        pm.get_plugin("nope")
    with pytest.raises(AmbiguousPlugin):
        pm.get_single_plugin()
    assert pm.find_single_plugin(PngExporter).plugin_name().endswith("PngExporter")
    assert pm.find_plugins(Exporter) == list(pm.get_plugins())

    class Other(Exporter):
        pass

    assert pm.find_plugins(Other, raise_not_found=False) == []
    assert pm.find_single_plugin(Other, raise_not_found=False) is None
    with pytest.raises(PluginNotFound):
        pm.find_single_plugin(Other)
    assert Exporters([]).get_plugins() == ()
    with pytest.raises(PluginNotFound):
        Exporters([]).get_single_plugin()


def test_results_are_immutable_and_reload_on_demand():
    pm = Exporters([_ep("a", "instance")])
    first = pm.get_plugins()
    assert isinstance(first, tuple)
    assert pm.get_plugins() is first
    assert pm.get_plugins(force_reload=True) is not first


P = TypeVar("P", bound=Exporter)


def test_managed_type_through_intermediate_managers():
    class Base(PluginManager[P]):
        EP_GROUP = GROUP

    class Concrete(Base[PngExporter]):
        pass

    class Deeper(Concrete):
        pass

    assert Concrete.managed_plugin_type() is PngExporter
    assert Deeper.managed_plugin_type() is PngExporter
    assert [type(p) for p in Deeper([_ep("a", "PngExporter"), _ep("b", "instance")]).get_plugins()] == [PngExporter]
    with pytest.raises(TypeError, match="no plugin type"):
        Base()

    class NoGroup(PluginManager[Exporter]):
        pass

    with pytest.raises(TypeError, match="EP_GROUP"):
        NoGroup()


def test_explicit_plugin_type_and_custom_instantiation():
    class WithArgs(PluginManager):
        EP_GROUP = GROUP
        plugin_type = Exporter

        def _instantiate_plugin_type(self, plugin_cls):
            return plugin_cls(x=42)

    [p] = WithArgs([_ep("a", "NeedsArgs")]).get_plugins()
    assert p.x == 42


def test_registry_report_is_plain_data_and_holds_no_manager_alive():
    gc.collect()  # managers of earlier tests
    pm = Exporters([_ep("a", "instance"), _ep("b", "future")])
    lazy = Exporters([_ep("a", "instance")])
    pm.get_plugins()
    reports = [r for r in PluginManagerRegistry.report() if r.group == GROUP]
    assert sorted(r.has_loaded for r in reports) == [False, True]
    loaded = next(r for r in reports if r.has_loaded)
    assert [p.name for p in loaded.plugins] == ["instance"]
    assert loaded.plugins[0].cls == "pm_plugin_samples.NamedExporter"
    assert loaded.broken[0].reason == "supports API 2, this host provides 1"
    assert loaded.manager.endswith("Exporters")
    json.dumps([r.to_dict() for r in reports])

    assert all(r.has_loaded for r in PluginManagerRegistry.report(load=True) if r.group == GROUP)
    del pm, lazy, reports, loaded
    gc.collect()
    assert not [m for m in PluginManagerRegistry.get_plugin_managers() if m.EP_GROUP == GROUP]


def test_plugin_defaults():
    p = PngExporter()
    assert PngExporter.plugin_type_name() == "PngExporter"
    assert p.plugin_origin is None
    assert p.plugin_info().name == "pm_plugin_samples.PngExporter"


def test_distributions_providing():
    found = distributions_providing("console_scripts")
    assert all(name == name.lower() for name in found)
    assert distributions_providing("tests.no.such.group") == {}

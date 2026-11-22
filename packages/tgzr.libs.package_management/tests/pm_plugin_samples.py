"""Entry point targets for test_plugin_manager."""

from __future__ import annotations

from dataclasses import dataclass

from tgzr.libs.package_management.plugin_manager import Plugin


class Exporter(Plugin):
    pass


class PngExporter(Exporter):
    pass


@dataclass(frozen=True)
class NamedExporter(Exporter):
    name: str
    api: int = 1

    def plugin_name(self) -> str:
        return self.name


class NotAnExporter:
    pass


class NeedsArgs(Exporter):
    def __init__(self, x):
        self.x = x


instance = NamedExporter("instance")
several = [NamedExporter("one"), NamedExporter("two"), PngExporter]
future = NamedExporter("future", api=2)
duplicate = NamedExporter("one")
wrong_class = NotAnExporter
wrong_value = {"name": "dict"}


def factory():
    return [NamedExporter("made")]


def failing_factory():
    raise RuntimeError("boom")


def factory_of_factory():
    return factory


def mixed_list():
    return (NamedExporter("good_in_mixed"), NamedExporter("future_in_mixed", api=2))

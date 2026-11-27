"""Choosing the installed branding by entry point (D67), its static folder and favicon."""

from __future__ import annotations

import logging
import re
from pathlib import Path

import pytest
from nicegui import ui
from tgzr.libs.nice import branding
from tgzr.libs.nice.branding import ENTRY_POINT_GROUP, Branding, find_branding_class, get_branding
from tgzr.libs.nice.branding.tgzr_branding import TGZRBranding

BUILT: list[str] = []


class Light(Branding):
    branding_weight = 1

    def __init__(self) -> None:
        BUILT.append("light")
        super().__init__()


class Heavy(Branding):
    branding_weight = 10

    def __init__(self) -> None:
        BUILT.append("heavy")
        super().__init__()


class AlsoHeavy(Branding):
    branding_weight = 10


class NotABranding:
    branding_weight = 100


class _EntryPoint:
    def __init__(self, name: str, value: object) -> None:
        self.name, self.value, self._value = name, f"tests:{name}", value

    def load(self) -> object:
        if isinstance(self._value, Exception):
            raise self._value
        return self._value


@pytest.fixture
def installed(monkeypatch):
    """``installed(name=value, ...)``: the entry points of the branding group."""
    BUILT.clear()
    for cls in (Light, Heavy, AlsoHeavy):
        cls._instance = None
    get_branding.cache_clear()

    def install(**values: object) -> None:
        eps = [_EntryPoint(name, value) for name, value in values.items()]

        def entry_points(*, group: str):
            assert group == ENTRY_POINT_GROUP
            return eps

        monkeypatch.setattr(branding.metadata, "entry_points", entry_points)

    yield install
    get_branding.cache_clear()


def test_none_installed_falls_back_to_tgzr(installed):
    installed()
    assert find_branding_class() is TGZRBranding


def test_the_highest_weight_wins_and_only_it_is_built(installed, monkeypatch):
    installed(light=Light, heavy=Heavy)
    chosen = get_branding()
    assert type(chosen) is Heavy and chosen is Heavy.get()
    assert BUILT == ["heavy"]
    assert get_branding() is chosen  # cached for the process


def test_a_tie_at_the_top_uses_the_first_by_name_and_warns(installed, caplog):
    """An org's branding and one installed from the hub, both at 10: the client starts (V3-D44)."""
    installed(light=Light, heavy=Heavy, also=AlsoHeavy)
    with caplog.at_level("WARNING", logger="tgzr.libs.nice.branding"):
        assert find_branding_class() is AlsoHeavy  # "also" < "heavy"
    assert re.search(r"\(10\): also .*AlsoHeavy.*, heavy .*Heavy.*using 'also'", caplog.text)


def test_a_tie_below_the_top_is_fine(installed):
    class OtherLight(Branding):
        branding_weight = 1

    installed(light=Light, other=OtherLight, heavy=Heavy)
    assert find_branding_class() is Heavy


def test_broken_and_wrong_entry_points_are_skipped(installed, caplog):
    installed(broken=ImportError("no module acme"), wrong=NotABranding, instance=Light(), light=Light)
    with caplog.at_level(logging.WARNING, logger="tgzr.libs.nice.branding"):
        assert find_branding_class() is Light
    messages = [r.getMessage() for r in caplog.records]
    assert any("'broken'" in m and "failed to load" in m for m in messages)
    assert any("'wrong'" in m and "not a Branding subclass" in m for m in messages)
    assert any("'instance'" in m and "not a Branding subclass" in m for m in messages)


def test_only_broken_ones_fall_back_to_tgzr(installed):
    installed(broken=RuntimeError("boom"))
    assert find_branding_class() is TGZRBranding


def test_tgzr_favicon_is_bundled():
    assert TGZRBranding.favicon(TGZRBranding.__new__(TGZRBranding)).is_file()
    assert Branding.favicon(Branding.__new__(Branding)) is None


def test_static_url():
    class Acme(Branding):
        name = "acme"

    assert Acme.static_url("img/logo.svg") == "/branding/acme/img/logo.svg"
    assert Acme.static_url("/logo.svg") == "/branding/acme/logo.svg"
    with pytest.raises(ValueError, match="has no name"):
        Branding.static_url("x")


def test_a_static_folder_needs_a_name(tmp_path):
    class Nameless(Branding):
        static_folder = tmp_path

    with pytest.raises(ValueError, match="no name"):
        Nameless()


def test_a_static_folder_must_exist(tmp_path):
    class Missing(Branding):
        name = "missing"
        static_folder = tmp_path / "nope"

    with pytest.raises(ValueError, match="not a folder"):
        Missing()


async def test_the_static_folder_is_served(simulate, tmp_path: Path):
    (tmp_path / "img").mkdir()
    (tmp_path / "img" / "logo.svg").write_text("<svg>acme</svg>")

    class Acme(Branding):
        name = "acme"
        static_folder = tmp_path

    def root() -> None:
        ui.label("page")

    async with simulate(root) as user:
        Acme()
        r = await user.http_client.get(Acme.static_url("img/logo.svg"))
        assert r.status_code == 200 and r.text == "<svg>acme</svg>"
        assert (await user.http_client.get(Acme.static_url("img/missing.svg"))).status_code == 404

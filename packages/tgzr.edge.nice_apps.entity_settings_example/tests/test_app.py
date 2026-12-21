"""The entity settings example in the client's shell (NiceGUI's user simulation), against a live
org: with its module (inherit, override, reset) and without it (the page says so)."""

from __future__ import annotations

from importlib.metadata import entry_points

import pytest
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.entity_settings_example.server
import tgzr.orgs.modules.tasks.server
from nc_helpers import FakeAgent, client_runtime, until, wait_until
from nc_live import *  # noqa: F403 - the live org fixtures
from nicegui.testing import User
from tgzr.edge.nice_apps.entity_settings_example import EntitySettingsExamplePlugin
from tgzr.edge.nice_apps.entity_settings_example.app import app
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.plugins import ENTRY_POINT_GROUP
from tgzr.edge.nice_client.ui import build_ui, prepare
from tgzr.orgs.modules.entity_settings_example import contract

URL = "/apps/entity_settings_example"
BASE = [tgzr.orgs.modules.directory.server.module, tgzr.orgs.modules.tasks.server.module]


@pytest.fixture
def first_party_modules():
    return [*BASE, tgzr.orgs.modules.entity_settings_example.server.module]


def test_the_entry_point_is_declared():
    [ep] = [e for e in entry_points(group=ENTRY_POINT_GROUP) if e.name == "entity_settings_example"]
    assert ep.load() is EntitySettingsExamplePlugin
    assert EntitySettingsExamplePlugin().get_app() is app
    assert list(app.pages) == ["/"]
    assert [h.stream_types for h in app.org_event_handlers] == [("settings.Value",)]


@pytest.fixture
def started(nc_live, org, issuer):
    """alice's client (an org admin), the org's entities (code -> id)."""
    url, ids = nc_live
    rt = client_runtime(url, issuer.token(sub="alice"), plugins=[app], agent=FakeAgent())
    prepare(rt)
    build_ui(rt)
    assert rt.session is not None and rt.session.signed_in()  # starts the stream
    wait_until(lambda: rt.document_push is not None and rt.document_push.connected)  # the org events
    yield rt, ids
    if rt.document_push is not None:
        rt.document_push.stop()
    if rt.document_sync is not None:
        rt.document_sync.cancel()


def effective(rt, entity_id):
    return contract.look.validate(rt.session.settings_explain(contract.look, entity_id).values)


async def origin_is(user: User, field: str, text: str) -> None:
    """The field's origin label reads ``text`` (should_see(text, marker=) would pass on the
    marker alone)."""

    def shown() -> bool:
        try:
            return any(e.text == text for e in user.find(marker=f"ese-{field}-origin").elements)
        except AssertionError:  # being rebuilt
            return False

    await until(shown, timeout=10)


async def set_color(user: User, value: str) -> None:
    user.find(marker="ese-color").elements.pop().set_value(value)
    user.find(marker="ese-color-set").click()


async def add_tag(user: User, tag: str) -> None:
    user.find(marker="ese-new-tag").type(tag)
    user.find(marker="ese-add-tag").click()


async def test_inherit_override_and_reset_each_field(user: User, started):
    rt, ids = started
    await user.open(URL)
    await user.should_see("Settings of the organization", retries=60)
    await origin_is(user, "color", "default")
    await user.should_see(marker="ese-no-tags", retries=60)

    # The org root: both fields set here.
    await set_color(user, "#FF0000")
    await origin_is(user, "color", "set here")
    await add_tag(user, "hero")
    await user.should_see(marker="ese-tag-hero", retries=60)
    await until(lambda: effective(rt, None) == contract.EntityLook(color="#ff0000", tags=["hero"]), timeout=10)

    # PX inherits both, from the organization.
    rt.context.set(EntityRef(ids["PX"], "project", "PX", "PX"))
    await user.should_see(marker="ese-path-crumb-0", retries=60)
    assert user.find(marker="ese-path-crumb-0").elements.pop().text == "PX"  # its path
    await origin_is(user, "color", "from the organization")
    await origin_is(user, "tags", "from the organization")
    await user.should_see(marker="ese-tag-hero", retries=60)

    # Override the color only: the tags stay inherited.
    await set_color(user, "#00ff00")
    await origin_is(user, "color", "set here")
    assert effective(rt, ids["PX"]) == contract.EntityLook(color="#00ff00", tags=["hero"])
    await origin_is(user, "tags", "from the organization")

    # A task under PX takes PX's color and the organization's tags.
    assert effective(rt, ids["T1"]) == contract.EntityLook(color="#00ff00", tags=["hero"])

    # Reset the color: the organization's again.
    user.find(marker="ese-color-reset").click()
    await origin_is(user, "color", "from the organization")
    await until(lambda: effective(rt, ids["PX"]).color == "#ff0000", timeout=10)

    # Adding a tag here sets the whole list here; removing one keeps the others.
    await add_tag(user, "night")
    await origin_is(user, "tags", "set here")
    await until(lambda: effective(rt, ids["PX"]).tags == ["hero", "night"], timeout=10)
    user.find(marker="ese-tag-hero").elements.pop().set_value(False)  # the chip's remove button
    await until(lambda: effective(rt, ids["PX"]).tags == ["night"], timeout=10)
    assert effective(rt, None).tags == ["hero"]  # the organization's list is left alone


async def test_the_path_picks_the_edited_entity_not_the_current_one(user: User, started, org):
    rt, ids = started
    rt.context.set(EntityRef(ids["PX"], "project", "PX", "PX"))
    await user.open(URL)
    await user.should_see(marker="ese-path-crumb-0", retries=60)  # no entity in the address: the current one
    user.find(marker="ese-path-under-0").click()  # the children of PX
    await user.should_see(marker="ese-path-child-T1", retries=60)
    user.find(marker="ese-path-child-T1").click()
    await user.should_see(marker="ese-path-crumb-1", retries=60)
    assert user.find(marker="ese-path-crumb-1").elements.pop().text == "T1"
    assert rt.context.entity.id == ids["PX"]  # the current entity is unchanged

    # the address's entity wins over the current one
    await user.open(f"{URL}/?at={ids['T1']}")
    await user.should_see(marker="ese-path-crumb-1", retries=60)
    assert user.find(marker="ese-path-crumb-1").elements.pop().text == "T1"


async def test_a_change_made_elsewhere_shows(user: User, started, org):
    rt, _ids = started
    await user.open(URL)
    await origin_is(user, "color", "default")
    from tgzr.orgs.org.auth import system_principal

    payload = {"entity_id": None, "key": contract.look.name, "values": {"tags": ["from-elsewhere"]}}
    org.commands.execute(system_principal("test"), "settings.Value", "set", payload)
    await user.should_see(marker="ese-tag-from-elsewhere", retries=60)  # the org event, no reload


async def test_an_invalid_color_is_not_sent(user: User, started):
    rt, _ids = started
    await user.open(URL)
    await user.should_see(marker="ese-color", retries=60)
    await set_color(user, "red")
    await user.should_see("A color is #rrggbb", retries=60)
    assert effective(rt, None).color == "#808080"


class TestWithoutTheModule:
    @pytest.fixture
    def first_party_modules(self):
        return BASE

    async def test_the_page_says_the_module_is_missing(self, user: User, started):
        await user.open(URL)
        await user.should_see(marker="modules-missing", retries=60)
        await user.should_see("entity_settings_example (not installed)", retries=60)
        await user.should_not_see(marker="ese-body")

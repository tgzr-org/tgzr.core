"""The app as the client loads it, and the standalone pages, with NiceGUI's user
simulation: the stories page, the deck's navigation (click zones, keys, the URL),
presenting, the notes, and every slide of every story."""

from __future__ import annotations

from importlib.metadata import EntryPoint, entry_points

import pytest
from nicegui import ui
from nicegui.testing import User
from tgzr.edge.nice_apps.discover.app import app as discover_app
from tgzr.edge.nice_apps.discover.stories import STORIES
from tgzr.edge.nice_client.app_manager import NiceAppManager
from tgzr.edge.nice_client.plugins import ENTRY_POINT_GROUP, load_plugins

EP = EntryPoint("discover", "tgzr.edge.nice_apps.discover.plugin:DiscoverPlugin", ENTRY_POINT_GROUP)
INTRO = STORIES[0]


def test_the_entry_point_is_declared():
    declared = [ep.value for ep in entry_points(group=ENTRY_POINT_GROUP) if ep.name == "discover"]
    assert declared == ["tgzr.edge.nice_apps.discover.plugin:DiscoverPlugin"]


def test_the_client_accepts_it():
    report = load_plugins([EP])
    assert report.refused == []
    [loaded] = report.loaded
    assert loaded.app is discover_app
    assert list(discover_app.pages) == ["/", "/{story_id}"]
    assert [p.path for p in discover_app.nav_pages()] == ["/"]


@pytest.fixture
async def manager() -> NiceAppManager:
    manager = NiceAppManager(load_plugins([EP]))
    manager.setup(org_url="https://org.test")
    await manager.startup()

    @ui.page("/")
    @ui.page("/{_:path}")
    async def root() -> None:
        async def enter(app) -> bool:
            return True

        ui.sub_pages(manager.routes(enter))
        await manager.connect()

    return manager


def key(user: User, name: str, *, shift: bool = False) -> None:
    args = {
        "action": "keydown",
        "key": name,
        "code": name,
        "location": 0,
        "repeat": False,
        "altKey": False,
        "ctrlKey": False,
        "metaKey": False,
        "shiftKey": shift,
    }
    user.find(kind=ui.keyboard).trigger("key", args)


def counter(user: User) -> str:
    [label] = user.find(marker="deck-counter").elements
    return label.text


def stage_classes(user: User) -> list[str]:
    [stage] = user.find(marker="deck-stage").elements
    return stage.classes


def root_classes(user: User) -> list[str]:
    [root] = user.find(marker="deck").elements
    return root.classes


async def test_the_stories_page_opens_a_story(user: User, manager):
    await user.open("/apps/discover")
    await user.should_see(marker=f"story-{INTRO.id}")
    await user.should_see(INTRO.title)
    user.find(marker=f"story-{INTRO.id}").click()
    await user.should_see(marker="deck-stage")
    assert counter(user) == f"1 / {len(INTRO.slides)}"


async def test_click_zones_reveal_the_steps_then_change_the_slide(user: User, manager):
    await user.open("/apps/discover/intro")
    await user.should_see(marker="deck-stage")
    assert INTRO.slides[0].steps == 2
    assert "deck-at-2" not in stage_classes(user)
    user.find(marker="deck-zone-next").click()
    assert counter(user) == f"1 / {len(INTRO.slides)}" and "deck-at-2" in stage_classes(user)
    user.find(marker="deck-zone-next").click()
    assert counter(user) == f"2 / {len(INTRO.slides)}" and "deck-at-2" not in stage_classes(user)
    user.find(marker="deck-zone-back").click()  # back to the first slide, all shown
    assert counter(user) == f"1 / {len(INTRO.slides)}" and "deck-at-2" in stage_classes(user)


async def test_keys_navigate(user: User, manager):
    total = len(INTRO.slides)
    await user.open("/apps/discover/intro")
    await user.should_see(marker="deck-stage")
    key(user, "End")
    assert counter(user) == f"{total} / {total}"
    key(user, "ArrowRight")  # the end: stays
    assert counter(user) == f"{total} / {total}"
    key(user, "Home")
    assert counter(user) == f"1 / {total}"
    key(user, "PageDown")
    key(user, " ")
    assert counter(user) == f"2 / {total}"
    key(user, "PageUp")
    assert counter(user) == f"1 / {total}" and "deck-at-2" in stage_classes(user)
    key(user, " ", shift=True)
    key(user, "ArrowLeft")  # the start: stays
    assert counter(user) == f"1 / {total}" and "deck-at-2" not in stage_classes(user)


async def test_the_url_opens_a_slide(user: User, manager):
    total = len(INTRO.slides)
    await user.open("/apps/discover/intro?slide=3")
    await user.should_see(marker="deck-stage")
    assert counter(user) == f"3 / {total}"
    await user.open("/apps/discover/intro?slide=999")
    await user.should_see(marker="deck-stage")
    assert counter(user) == f"{total} / {total}"
    await user.open("/apps/discover/intro?slide=abc")
    await user.should_see(marker="deck-stage")
    assert counter(user) == f"1 / {total}"


async def test_the_client_knows_the_slide_shown(user: User, manager):
    """The app switcher comes back to it."""
    await user.open("/apps/discover/intro?slide=3")
    await user.should_see(marker="deck-stage")
    user.find(marker="deck-outline-5").click()
    assert user.client is not None
    assert user.client.sub_pages_router.current_path == "/apps/discover/intro?slide=5"


async def test_an_unknown_story_says_so(user: User, manager):
    await user.open("/apps/discover/nope")
    await user.should_see(marker="unknown-story")


async def test_the_stories_button_goes_back_to_the_stories(user: User, manager):
    await user.open("/apps/discover/intro?slide=3")
    await user.should_see(marker="deck-stage")
    user.find(marker="deck-stories").click()
    await user.should_see(marker="stories")


async def test_presenting_black_screen_and_notes(user: User, manager):
    await user.open("/apps/discover/intro")
    await user.should_see(marker="deck-stage")
    [fullscreen] = user.find(kind=ui.fullscreen).elements
    user.find(marker="deck-present").click()
    assert "deck-presenting" in root_classes(user) and fullscreen.value
    key(user, "b")
    assert "deck-blank" in root_classes(user)
    user.find(marker="deck-black").click()
    assert "deck-blank" not in root_classes(user)
    key(user, " ")  # Space still advances after the click on Present
    assert "deck-at-2" in stage_classes(user)
    key(user, "n")  # no notes while presenting
    assert "deck-show-notes" not in root_classes(user)
    fullscreen.value = False  # the user pressed Escape: the browser left fullscreen
    assert "deck-presenting" not in root_classes(user)

    key(user, "n")
    assert "deck-show-notes" in root_classes(user)
    [notes] = user.find(marker="deck-notes-text").elements
    assert notes.content == INTRO.slides[0].notes
    user.find(marker="deck-outline-4").click()
    assert counter(user) == f"4 / {len(INTRO.slides)}"
    assert notes.content == INTRO.slides[3].notes


@pytest.mark.parametrize("story", STORIES, ids=lambda s: s.id)
async def test_every_slide_shows_without_error(user: User, manager, story):
    for n, slide in enumerate(story.slides, start=1):
        await user.open(f"/apps/discover/{story.id}?slide={n}")
        await user.should_see(marker="deck-stage")
        assert counter(user) == f"{n} / {len(story.slides)}"
        await user.should_not_see(marker="deck-slide-error")
        for _ in range(slide.steps - 1):
            key(user, "ArrowRight")
        assert counter(user) == f"{n} / {len(story.slides)}"


async def test_the_intro_apps_slide_adds_apps(user: User, manager):
    await user.open("/apps/discover/intro?slide=4")
    await user.should_see(marker="intro-get-chat")
    user.find(marker="intro-get-chat").click()
    await user.should_see(marker="icon-chat")
    assert counter(user) == f"4 / {len(INTRO.slides)}"  # the click did not change the slide

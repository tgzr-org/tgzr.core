"""Stories and symbols, without a page."""

from __future__ import annotations

import subprocess
import sys

import pytest
from tgzr.edge.nice_apps.discover.deck import Slide, Story, SymbolBank, SymbolError
from tgzr.edge.nice_apps.discover.deck.symbols import SHARED_DIR, load_symbol
from tgzr.edge.nice_apps.discover.stories import STORIES, get_story
from tgzr.edge.nice_apps.discover.views import parse_slide


def test_the_intro_story_is_first_and_about_five_minutes():
    intro = STORIES[0]
    assert intro.id == "intro" and get_story("intro") is intro
    assert intro.minutes == 5 and 8 <= len(intro.slides) <= 15
    assert all(slide.notes for slide in intro.slides)
    assert get_story("nope") is None
    assert len({s.id for s in STORIES}) == len(STORIES)


@pytest.mark.parametrize("story", STORIES, ids=lambda s: s.id)
def test_every_symbol_of_a_story_loads(story):
    bank = SymbolBank.for_story(story.id, story.symbols_dir)
    shared = {p.stem for p in SHARED_DIR.glob("*.svg")}
    assert shared <= set(bank.symbols)
    own = [i for i in bank.symbols if i.startswith(f"{story.id}.")]
    assert own, "a story's symbols folder holds its own symbols"
    sprite = bank.sprite()
    assert sprite.count("<symbol ") == len(bank.symbols) and "ns0:" not in sprite


def test_a_story_symbol_is_named_after_its_story(tmp_path):
    (tmp_path / "desk.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 10"><rect/></svg>')
    bank = SymbolBank.for_story("demo", tmp_path)
    assert bank.get(".desk") is bank.get("demo.desk")
    assert bank.get(".desk").aspect == 0.5 and bank.get(".desk").dom_id == "tgzr-sym-demo--desk"
    with pytest.raises(SymbolError, match="unknown symbol 'demo.nope': add nope.svg to the story's symbols"):
        bank.get(".nope")
    with pytest.raises(SymbolError, match="unknown symbol 'nope': add nope.svg to the shared symbols"):
        bank.get("nope")


@pytest.mark.parametrize(
    ("markup", "error"),
    [
        ("<svg ", "not valid SVG"),
        ('<svg xmlns="http://www.w3.org/2000/svg"><rect/></svg>', "give the <svg> a viewBox"),
        ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"><g id="x"/></svg>', "no id inside a symbol"),
        ('<g xmlns="http://www.w3.org/2000/svg"/>', "the root element is not <svg>"),
    ],
)
def test_a_symbol_file_that_cannot_be_used_says_why(tmp_path, markup, error):
    path = tmp_path / "bad.svg"
    path.write_text(markup)
    with pytest.raises(SymbolError, match=error):
        load_symbol(path, "bad")


def test_a_width_and_height_stand_for_a_viewbox(tmp_path):
    path = tmp_path / "s.svg"
    path.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="40" height="20"><rect/></svg>')
    assert load_symbol(path, "s").view_box == (0, 0, 40, 20)


def test_a_story_checks_its_fields(tmp_path):
    slide = Slide(title="One", render=lambda s: None)
    with pytest.raises(ValueError, match="symbols_dir is not a folder"):
        Story(id="x", title="X", minutes=1, slides=[slide], symbols_dir=tmp_path / "missing")
    with pytest.raises(ValueError):
        Story(id="Not An Id", title="X", minutes=1, slides=[slide])
    with pytest.raises(ValueError):
        Story(id="x", title="X", minutes=1, slides=[])
    with pytest.raises(ValueError):
        Slide(title="Too many", render=lambda s: None, steps=99)


def test_parse_slide():
    assert [parse_slide(v) for v in ("3", "0", "-2", "abc", "")] == [3, 1, 1, 1, 1]


def test_the_standalone_deck_does_not_import_the_client():
    code = (
        "import sys; from tgzr.edge.nice_apps.discover import standalone, views; "
        "assert 'tgzr.edge.nice_client' not in sys.modules, sorted(m for m in sys.modules if 'nice_client' in m)"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_the_overview_world_checks_its_links():
    from tgzr.edge.nice_apps.discover.stories.overview.schema import Link, Part, World

    parts = {p.id: p for p in (Part("a", "A", 0, 0, 10, 10), Part("b", "B", 20, 0, 10, 10))}
    world = World(parts, [Link("a", "b", "uses")])
    assert world.link("b", "a").label == "uses"
    with pytest.raises(ValueError, match="no link between 'a' and 'a'"):
        world.link("a", "a")
    with pytest.raises(ValueError, match="no part 'c'"):
        World(parts, [Link("a", "c")])
    with pytest.raises(ValueError, match="two links between b and a"):
        World(parts, [Link("a", "b"), Link("b", "a")])


def test_the_overview_camera_centers_what_it_frames():
    from tgzr.edge.nice_apps.discover.stories.overview.schema import VIEW, camera_transform

    vx, vy, vw, vh = VIEW
    # The view's own rectangle needs no zoom and no move.
    assert camera_transform(VIEW) == "translate(0.0000%, 0.0000%) scale(1.00000)"
    # Half the view's size: twice as big, its corner at the view's corner.
    t = camera_transform((vx, vy, vw / 2, vh / 2))
    assert t.endswith("scale(2.00000)") and t.startswith(f"translate({-vx / 1920 * 100:.4f}%, {-vy / 1080 * 100:.4f}%)")

import pytest
from nicegui import ui
from tgzr.libs.nice.tools.juice import Juice, juice


@pytest.fixture
def calls(monkeypatch) -> list[tuple[str, tuple]]:
    """What the page asked the browser to play."""
    made: list[tuple[str, tuple]] = []
    monkeypatch.setattr(Juice, "run_method", lambda self, name, *args, **kwargs: made.append((name, args)))
    return made


async def test_one_juice_per_page_in_its_layout(simulate, calls):
    seen = {}

    def root():
        with ui.card():
            seen["a"] = juice()
        seen["b"] = juice()

    async with simulate(root) as user:
        await user.open("/")
        assert seen["a"] is seen["b"]
        assert seen["a"].parent_slot.parent is user.client.layout  # a refreshed part of the page leaves it


async def test_effects_send_element_ids_and_check_their_arguments(simulate, calls):
    made = {}

    def root():
        made["tiles"] = [ui.label("a"), ui.label("b")]
        made["box"] = ui.checkbox("done")

    async with simulate(root) as user:
        await user.open("/")
        a, b = made["tiles"]
        box = made["box"]
        with user.client.layout:
            fx = juice()
        fx.fireworks()
        fx.poppers()
        fx.wave(a, [a, b])
        fx.wave(a, "[data-tile]")
        fx.burst(box, "stars", 0.5)
        fx.bounce(box)
        fx.hop(a, 0.6)
        fx.squash(a)
        assert calls == [
            ("fireworks", (3,)),
            ("poppers", ()),
            ("wave", (a.id, [a.id, b.id])),
            ("wave", (a.id, "[data-tile]")),
            ("burst", (box.id, "stars", 0.5)),
            ("bounce", (box.id, 1.0)),
            ("hop", (a.id, 0.6)),
            ("squash", (a.id, 1.0)),
        ]
        fx.burst(box, "sparks", 1.0, ["#ff00ff", "#00ffff"])
        assert calls[-1] == ("burst", (box.id, "sparks", 1.0, ["#ff00ff", "#00ffff"]))
        with pytest.raises(ValueError):
            fx.burst(box, colors=["magenta"])
        with pytest.raises(ValueError):
            fx.fireworks(0)
        with pytest.raises(ValueError):
            fx.burst(box, "confetti")  # type: ignore[arg-type]


async def test_reduced_motion_follows_the_system_unless_set(simulate, calls):
    made = {}

    def root():
        made["fx"] = Juice()

    async with simulate(root) as user:
        await user.open("/")
        fx = made["fx"]
        assert fx.reduced is None and "reduced" not in fx.props
        fx.reduced = True
        assert fx.props["reduced"] is True
        fx.reduced = None
        assert "reduced" not in fx.props
        with user.client.layout:
            assert Juice(reduced=False).props["reduced"] is False

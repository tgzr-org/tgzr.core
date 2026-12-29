from dataclasses import asdict

import pytest
from nicegui import ui
from tgzr.libs.nice.data.schematic_view import NoPanElem, Port, SchematicView, Wire, schematic_view
from tgzr.libs.nice.demo.app import root as demo_root


def sent(view: SchematicView) -> list[tuple]:
    """The wires as the browser gets them."""
    return [
        (w["from_port"], w["to_port"], w["style"], w["from_color"], w["to_color"])
        for w in view._to_dict()["props"]["wires"]
    ]


async def test_wires(simulate):
    made = {}

    def root():
        made["view"] = SchematicView()

    async with simulate(root) as user:
        await user.open("/")
        view = made["view"]
        assert view.add_wire("a", "b") == Wire("a", "b", "hbezier")
        view.add_wire("b", "c", style="straight", from_color="primary", to_color="#ff0000")
        assert sent(view) == [
            ("a", "b", "hbezier", None, None),
            ("b", "c", "straight", "var(--q-primary)", "#ff0000"),
        ]
        view.add_wire("a", "b", style="vbezier")  # the same ports: their wire changes
        assert [w.style for w in view.wires] == ["vbezier", "straight"]
        assert view.has_wire("c") and not view.has_wire("d")

        view.remove_wire("b", "a")  # the other way round: another wire
        assert len(view.wires) == 2
        view.remove_wires("c")
        assert sent(view) == [("a", "b", "vbezier", None, None)]
        view.clear_wires()
        assert sent(view) == [] and view.wires == []

        for bad in ({"style": "bezier"}, {"from_color": "green-7"}):
            with pytest.raises(ValueError):
                view.add_wire("a", "b", **bad)
        assert view.wires == []


async def test_many_wires_and_ports_stay_cheap(simulate, monkeypatch):
    made, built = {}, []
    monkeypatch.setattr(schematic_view, "asdict", lambda wire: built.append(wire) or asdict(wire))

    def root():
        made["view"] = view = SchematicView()
        with view.viewport:
            for i in range(50):
                Port(f"p{i}")

    async with simulate(root) as user:
        await user.open("/")
        view, client = made["view"], made["view"].client
        built.clear()
        for i in range(49):
            view.add_wire(f"p{i}", f"p{i + 1}")
        view.remove_wire("p0", "p1")
        assert built == []  # nothing is built before it is sent
        assert len(sent(view)) == len(built) == 48
        assert "tgzr-port" not in client.head_html + client.body_html  # the browser has the style, once


async def test_zoom_is_told_by_the_browser_and_asked_of_it(simulate, monkeypatch):
    made, zooms, calls = {}, [], []

    def root():
        made["view"] = SchematicView(on_zoom=lambda e: zooms.append((e.previous_value, e.value)))

    async with simulate(root) as user:
        await user.open("/")
        view = made["view"]
        user.find(SchematicView).trigger("zoom", 144)
        user.find(SchematicView).trigger("zoom", 80.5)
        assert zooms == [(100, 144), (144, 80.5)] and view.zoom == 80.5

        monkeypatch.setattr(view, "run_method", lambda *args: calls.append(args))
        view.zoom_in()
        view.zoom_out()
        view.zoom_reset()
        view.zoom_to_fit(padding=10)
        view.pan(5, -5)
        view.reveal(view.viewport)
        assert calls == [
            ("zoomStep", 1),
            ("zoomStep", -1),
            ("setZoom", 100),
            ("zoomToFit", 10, 100),
            ("panBy", 5, -5),
            ("reveal", view.viewport.html_id, 24),
        ]


async def test_wires_made_by_the_user(simulate, monkeypatch):
    made, joined, clicked, calls = {}, [], [], []

    def root():
        made["view"] = view = SchematicView(can_connect=lambda a, b: b.endswith("in"))
        with view.viewport:
            for port in ("a.out", "a.in", "b.in", "b.out"):
                Port(port)
        assert not view._props["connects"] and not view._props["clicks-wires"]  # a plain view: nothing to edit
        view.on_connect(lambda e: joined.append((e.from_port, e.to_port, e.x, e.y)))
        view.on_wire_click(lambda e: clicked.append(e.wire))
        assert view._props["connects"] and view._props["clicks-wires"]

    async with simulate(root) as user:
        await user.open("/")
        view = made["view"]
        monkeypatch.setattr(view, "run_method", lambda *args: calls.append(args))
        browser = user.find(SchematicView)
        browser.trigger("connect-start", "a.out")
        view.start_connect("a.in")
        view.cancel_connect()
        assert calls == [
            ("allow", "a.out", ["a.in", "b.in"]),
            ("startLink", "a.in", True, ["b.in"]),
            ("endLink",),
        ]
        browser.trigger("connect", {"from": "a.out", "to": "b.in", "x": 1, "y": 2})
        browser.trigger("connect", {"from": "a.out", "to": None, "x": 3, "y": 4})
        browser.trigger("connect", {"from": "a.out", "to": "b.out", "x": 5, "y": 6})  # refused
        assert joined == [("a.out", "b.in", 1, 2), ("a.out", None, 3, 4)]
        assert view.wires == []  # the view only tells

        wire = view.add_wire("a.out", "b.in", width=4)
        browser.trigger("wire-click", {"from": "a.out", "to": "b.in", "x": 0, "y": 0})
        browser.trigger("wire-click", {"from": "b.out", "to": "b.in", "x": 0, "y": 0})  # not there any more
        assert clicked == [wire] and view._to_dict()["props"]["wires"][0]["width"] == 4
        view.grid = True
        assert view.grid and view._props["grid"]


async def test_limits_are_checked(simulate):
    def root():
        for bad in ({"min_zoom": 0}, {"min_zoom": 150}, {"max_zoom": 50}, {"zoom_speed": 1}):
            with pytest.raises(ValueError):
                SchematicView(**bad)
        ui.label("done")

    async with simulate(root) as user:
        await user.open("/")
        await user.should_see("done")


async def test_ports_open_click_and_color(simulate):
    made, clicks = {}, []

    def root():
        with SchematicView().viewport:
            made["port"] = Port(
                "a.in", color="positive", on_click=lambda: clicks.append(made["port"].toggle_open())
            ).mark("in")
            made["quiet"] = Port("a.out", open=True)
            made["list"] = NoPanElem()

    async with simulate(root) as user:
        await user.open("/")
        port, quiet = made["port"], made["quiet"]
        (dot,) = list(port)
        assert dot._props["data-port-id"] == "a.in"
        assert dot._props["data-port-color"] == port._style["--port-color"] == "var(--q-positive)"
        assert not port.open and quiet.open and "tgzr-port-open" in quiet._classes
        assert "tgzr-port-clickable" in port._classes and "tgzr-port-clickable" not in quiet._classes

        user.find(marker="in").click()
        assert clicks == [True] and port.open and "tgzr-port-open" in port._classes
        port.color = "#123456"
        assert dot._props["data-port-color"] == "#123456"
        with pytest.raises(ValueError):
            port.color = "green-7"
        assert port.color == "#123456"
        assert made["list"]._props["data-no-pan"] is True


async def test_corners(simulate):
    def root():
        view = SchematicView()
        with view.hud("top-right"):
            ui.label("one")
        with view.hud("top-right"):  # the same corner again: added to it
            ui.label("two")
        with pytest.raises(ValueError):
            view.hud("middle")  # type: ignore[arg-type]

    async with simulate(root) as user:
        await user.open("/")
        await user.should_see("one")
        await user.should_see("two")


async def test_demo(simulate):
    async with simulate(demo_root) as user:
        await user.open("/data.schematic_view/SchematicView")
        await user.should_see("Drag to pan")
        await user.should_not_see("Rig v001")
        user.find(marker="in-Rig").click()
        await user.should_see("Rig v001")
        (view,) = user.find(SchematicView).elements
        assert len(view.wires) == 7

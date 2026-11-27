import asyncio
import json
import subprocess
import sys

import httpx
import pytest
from nicegui import ui
from tgzr.libs.nice.demo.app import root as demo_root
from tgzr.libs.nice.tools.remote_ui import RemoteRenderer, RemoteUI, RemoteUIError, actions, element, validate
from tgzr.libs.nice.tools.remote_ui.builder import RemoteContainer, RemoteElement
from tgzr.libs.nice.tools.remote_ui.render import describe_action

BACKEND = "https://backend.test"


async def eventually(condition, timeout: float = 2.0) -> None:
    """Wait for async event handlers (clicks run them as background tasks)."""
    for _ in range(int(timeout / 0.01)):
        if condition():
            return
        await asyncio.sleep(0.01)
    assert condition()


def form_doc() -> dict:
    ui_ = RemoteUI()
    with ui_.card().mark("card"):
        ui_.input("Name", value="Ada").mark("name")
        ui_.switch("Active", value=True).mark("active")
        ui_.button(
            "Save",
            on_click=ui_.actions.post(
                "/save", values={"who": "name", "active": "active"}, json={"form": "demo"}, target="result"
            ),
        ).mark("save")
        ui_.column().mark("result")
        with ui_.dialog().mark("dialog"):
            ui_.label("In the dialog")
    return ui_.dump()


# -- builder -----------------------------------------------------------------------------------


def test_import_needs_neither_nicegui_nor_httpx():
    code = (
        "import sys; from tgzr.libs.nice.tools.remote_ui import RemoteUI; RemoteUI().label('x'); "
        "assert 'nicegui' not in sys.modules and 'httpx' not in sys.modules, sorted(sys.modules)"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_catalog_is_derived_from_the_methods():
    catalog = RemoteUI.catalog()
    assert catalog["button"].params == ("text", "on_click", "color", "icon")
    assert catalog["button"].events == ("on_click",)
    assert catalog["row"].container and not catalog["label"].container
    assert catalog["input"].value and catalog["input"].factory == "nicegui.ui.input"
    assert catalog["link"].url_params == ("target",)
    assert catalog["sortable"].factory == "tgzr.libs.nice.data.sortable.Sortable"
    assert "html" not in catalog and "dump" not in catalog


def test_dump_records_nesting_and_only_passed_arguments():
    ui_ = RemoteUI()
    with ui_.row(align_items="center"):
        ui_.label("a")
        with ui_.column():
            ui_.button("b", on_click=actions.notify("hi"))
    ui_.separator()
    doc = ui_.dump()
    assert doc == json.loads(json.dumps(doc))
    assert doc == {
        "remote_ui": 1,
        "elements": [
            {
                "type": "row",
                "kwargs": {"align_items": "center"},
                "children": [
                    {"type": "label", "kwargs": {"text": "a"}},
                    {
                        "type": "column",
                        "kwargs": {},
                        "children": [
                            {
                                "type": "button",
                                "kwargs": {"text": "b"},
                                "events": {"on_click": [{"action": "notify", "message": "hi"}]},
                            }
                        ],
                    },
                ],
            },
            {"type": "separator", "kwargs": {}},
        ],
    }


def test_classes_style_props_mark_tooltip():
    ui_ = RemoteUI()
    label = ui_.label("x").classes("a b").classes("c", remove="a").style("color: red; margin: 0")
    label.style(remove="margin: 0").props('flat color=primary label="a b"').props(remove="flat")
    label.mark("one two").tooltip("tip")
    node = ui_.dump()["elements"][0]
    assert node["classes"] == ["b", "c"]
    assert node["style"] == {"color": "red"}
    assert node["props"] == {"color": "primary", "label": "a b"}
    assert node["markers"] == ["one", "two"]
    assert node["tooltip"] == "tip"
    assert isinstance(label, RemoteElement) and not isinstance(label, RemoteContainer)


@pytest.mark.parametrize(
    "build",
    [
        lambda u: u.button("x", on_click=lambda: None),  # code
        lambda u: u.button("x", on_click={"action": "eval"}),  # unknown action
        lambda u: u.label(object()),  # not JSON
        lambda u: u.label("x", color="red"),  # not a parameter
        lambda u: u.label("x").props(":value=alert(1)"),  # evaluated by NiceGUI
        lambda u: u.label("x").props("onclick=x"),
        lambda u: u.label("x").props("v-html=x"),
        lambda u: u.label("x").style("background: url(https://evil)"),
        lambda u: u.link("x", "javascript:alert(1)"),
        lambda u: u.image("data:image/svg+xml,<svg/>"),
        lambda u: u.button("x", on_click=actions.navigate("JavaScript:alert(1)")),
        lambda u: u.label("x").mark("not valid!"),
    ],
)
def test_builder_rejects(build):
    with pytest.raises(RemoteUIError):
        build(RemoteUI())


def test_with_on_a_non_container_is_an_error():
    ui_ = RemoteUI()
    with pytest.raises((AttributeError, TypeError)):
        with ui_.label("x"):  # type: ignore[attr-defined]
            pass


def test_subclass_adds_an_element():
    class MyUI(RemoteUI):
        @element("nicegui.ui.knob", value=True)
        def knob(self, value: float = 0.0, *, min: float = 0.0, max: float = 1.0) -> RemoteElement: ...  # noqa: A002

    ui_ = MyUI()
    ui_.knob(0.3, max=2)
    assert ui_.dump()["elements"] == [{"type": "knob", "kwargs": {"value": 0.3, "max": 2}}]
    assert "knob" in MyUI.catalog() and "knob" not in RemoteUI.catalog()


@pytest.mark.parametrize(
    "doc",
    [
        {"remote_ui": 2, "elements": []},
        {"elements": []},
        {"remote_ui": 1, "elements": [{"type": "html", "kwargs": {"content": "<script>"}}]},
        {"remote_ui": 1, "elements": [{"type": "markdown", "kwargs": {"content": "x", "sanitize": False}}]},
        {"remote_ui": 1, "elements": [{"type": "label", "kwargs": {}, "props": {":x": "1"}}]},
        {"remote_ui": 1, "elements": [{"type": "label", "kwargs": {}, "children": [{"type": "label"}]}]},
        {"remote_ui": 1, "elements": [{"type": "label", "kwargs": {}, "events": {"on_click": []}}]},
        {"remote_ui": 1, "elements": [{"type": "button", "kwargs": {"on_click": "x"}}]},
        {
            "remote_ui": 1,
            "elements": [{"type": "button", "events": {"on_click": [{"action": "custom", "name": "x", "args": {}}]}}],
        },
    ],
)
def test_validate_rejects(doc):
    with pytest.raises(RemoteUIError):
        validate(doc, RemoteUI.catalog(), custom_actions=())


def test_command_action_shape():
    ui_ = RemoteUI()
    ui_.input("Name").mark("new-name")
    ui_.button(
        "Create",
        on_click=ui_.actions.command("org.Role.create", values={"name": "new-name"}, payload={"permissions": []}),
    )
    ui_.button("Delete", on_click=ui_.actions.command("org.Role.delete", "r1", expected_version=3))
    create, delete = (node["events"]["on_click"][0] for node in ui_.dump()["elements"][1:])
    assert create == {
        "action": "command",
        "command": "org.Role.create",
        "payload": {"permissions": []},
        "values": {"name": "new-name"},
    }
    assert delete == {"action": "command", "command": "org.Role.delete", "aggregate_id": "r1", "expected_version": 3}


@pytest.mark.parametrize(
    "action",
    [
        actions.command("Role.create"),  # no namespace
        actions.command("org.Role.create-it"),
        actions.command("org..create"),
        {"action": "command", "command": "org.Role.create", "aggregate_id": 7},
        {"action": "command", "command": "org.Role.create", "expected_version": -1},
        {"action": "command", "command": "org.Role.create", "expected_version": True},
        {"action": "command", "command": "org.Role.create", "url": "/elsewhere"},
        {"action": "command"},
    ],
)
def test_validate_rejects_a_bad_command(action):
    doc = {"remote_ui": 1, "elements": [{"type": "button", "events": {"on_click": [action]}}]}
    with pytest.raises(RemoteUIError):
        validate(doc, RemoteUI.catalog())
    with pytest.raises(RemoteUIError):
        RemoteUI().button("x", on_click=action)


def test_validate_accepts_a_null_aggregate_id():
    action = {"action": "command", "command": "org.Role.create", "aggregate_id": None}
    validate({"remote_ui": 1, "elements": [{"type": "button", "events": {"on_click": [action]}}]}, RemoteUI.catalog())


# -- renderer ----------------------------------------------------------------------------------


class Backend:
    """A fake backend behind httpx.MockTransport."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.responses: dict[str, object] = {}

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        response = self.responses[request.url.path]
        return response if isinstance(response, httpx.Response) else httpx.Response(200, json=response)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handle), base_url=BACKEND)


def result_doc(text: str) -> dict:
    ui_ = RemoteUI()
    ui_.label(text)
    return ui_.dump()


def renderer_page(backend: Backend, doc: dict, made: dict, **options):
    def root():
        made["errors"] = []
        made["renderer"] = RemoteRenderer(
            client=backend.client(),
            headers=lambda: {"Authorization": "Bearer t"},
            on_error=made["errors"].append,
            **options,
        )
        made["root"] = made["renderer"].render(doc)

    return root


async def test_render_builds_elements_with_markers(simulate):
    made: dict = {}
    async with simulate(renderer_page(Backend(), form_doc(), made)) as user:
        await user.open("/")
        renderer: RemoteRenderer = made["renderer"]
        assert isinstance(renderer.find("name"), ui.input) and renderer.find("name").value == "Ada"
        assert isinstance(renderer.find("card"), ui.card)
        await user.should_see("Save")
        with pytest.raises(RemoteUIError):
            renderer.find("nothing")


async def test_post_sends_values_and_renders_the_response_into_the_target(simulate):
    backend, made = Backend(), {}
    backend.responses["/save"] = result_doc("Saved Ada")
    async with simulate(renderer_page(backend, form_doc(), made)) as user:
        await user.open("/")
        user.find("Save").click()
        await user.should_see("Saved Ada")
        request = backend.requests[-1]
        assert request.method == "POST" and str(request.url) == f"{BACKEND}/save"
        assert json.loads(request.content) == {"form": "demo", "who": "Ada", "active": True}
        assert request.headers["authorization"] == "Bearer t"
        result = made["renderer"].find("result")
        assert [type(c) for c in result] == [ui.label]
        assert made["errors"] == []


def command_doc() -> dict:
    ui_ = RemoteUI()
    ui_.input("Name", value="reactor").mark("new-name")
    ui_.select(["a:read", "b:write"], value=["a:read"], multiple=True).mark("new-perms")
    ui_.button(
        "Create",
        on_click=[
            ui_.actions.command(
                "org.Role.create",
                values={"name": "new-name", "permissions": "new-perms"},
                payload={"name": "static", "note": "kept"},
            ),
            ui_.actions.notify("Role created"),
        ],
    )
    ui_.button("Delete", on_click=ui_.actions.command("org.Role.delete", "r1", expected_version=2))
    return ui_.dump()


async def test_command_posts_the_envelope_with_values_merged_over_payload(simulate):
    backend, made = Backend(), {}
    backend.responses["/commands"] = {"command_id": "c1", "aggregate_id": "r9", "position": 4, "events": ["e1"]}
    async with simulate(renderer_page(backend, command_doc(), made)) as user:
        await user.open("/")
        user.find("Create").click()
        await user.should_see("Role created")
        request = backend.requests[-1]
        assert request.method == "POST" and str(request.url) == f"{BACKEND}/commands"
        assert request.headers["authorization"] == "Bearer t"
        assert json.loads(request.content) == {
            "command": "org.Role.create",
            "aggregate_id": None,
            "expected_version": None,
            "payload": {"name": "reactor", "note": "kept", "permissions": ["a:read"]},
        }
        user.find("Delete").click()
        await eventually(lambda: len(backend.requests) == 2)
        assert json.loads(backend.requests[-1].content) == {
            "command": "org.Role.delete",
            "aggregate_id": "r1",
            "expected_version": 2,
            "payload": {},
        }
        assert made["errors"] == []


async def test_command_keeps_the_base_url_path(simulate):
    backend, made = Backend(), {}
    backend.responses["/org/api/commands"] = {"command_id": "c1", "aggregate_id": "r1", "position": 1}
    page = renderer_page(backend, command_doc(), made, base_url=f"{BACKEND}/org/api/")
    async with simulate(page) as user:
        await user.open("/")
        user.find("Delete").click()
        await eventually(lambda: len(backend.requests) == 1)
        assert str(backend.requests[0].url) == f"{BACKEND}/org/api/commands"
        assert made["errors"] == []


async def test_command_problem_detail_is_shown(simulate):
    backend, made = Backend(), {}
    backend.responses["/commands"] = httpx.Response(
        409,
        json={"type": "about:blank", "title": "Conflict", "status": 409, "detail": "role 'reactor' already exists"},
        headers={"content-type": "application/problem+json"},
    )
    async with simulate(renderer_page(backend, command_doc(), made)) as user:
        await user.open("/")
        user.find("Create").click()
        await user.should_see("Action failed: role 'reactor' already exists")
        await user.should_not_see("Role created")  # the actions after a failed one do not run
        assert [str(e) for e in made["errors"]] == ["role 'reactor' already exists"]


@pytest.mark.parametrize("target", [None, "missing", "name"])  # none, unknown, not a container
async def test_document_response_without_a_valid_target_is_an_error(simulate, target):
    backend, made = Backend(), {}
    backend.responses["/doc"] = result_doc("Should not show")
    ui_ = RemoteUI()
    ui_.input("Name").mark("name")
    ui_.button("Go", on_click=actions.get("/doc", target=target))
    async with simulate(renderer_page(backend, ui_.dump(), made)) as user:
        await user.open("/")
        before = len(list(made["root"].descendants()))
        user.find("Go").click()
        await user.should_see("Action failed")
        assert len(made["errors"]) == 1 and isinstance(made["errors"][0], RemoteUIError)
        assert len(list(made["root"].descendants())) == before
        await user.should_not_see("Should not show")


async def test_actions_response_is_run(simulate):
    backend, made = Backend(), {}
    backend.responses["/check"] = {
        "actions": [actions.notify("Checked!", type="positive"), actions.set_value("name", "Bob")]
    }
    ui_ = RemoteUI()
    ui_.input("Name").mark("name")
    ui_.button("Check", on_click=actions.get("/check", values=["name"]))
    async with simulate(renderer_page(backend, ui_.dump(), made)) as user:
        await user.open("/")
        user.find("Check").click()
        await user.should_see("Checked!")
        assert backend.requests[-1].url.params["name"] == ""
        await eventually(lambda: made["renderer"].find("name").value == "Bob")


async def test_set_value_open_close_and_navigate(simulate):
    made: dict = {}
    ui_ = RemoteUI()
    ui_.input("Name").mark("name")
    with ui_.dialog().mark("dialog"):
        ui_.label("Hello dialog")
    ui_.button("Open", on_click=[actions.set_value("name", "Zoe"), actions.open("dialog")])
    ui_.button("Close", on_click=actions.close("dialog"))
    ui_.button("Away", on_click=actions.navigate("/elsewhere"))
    async with simulate(renderer_page(Backend(), ui_.dump(), made)) as user:
        await user.open("/")
        renderer = made["renderer"]
        user.find("Open").click()
        await eventually(lambda: renderer.find("dialog").value is True)
        assert renderer.find("name").value == "Zoe"
        user.find("Close").click()
        await eventually(lambda: renderer.find("dialog").value is False)
        user.find("Away").click()
        await user.should_see("Away")  # navigation is simulated; no error reported
        assert made["errors"] == []


async def test_requests_are_limited_to_allowed_origins(simulate):
    backend, made = Backend(), {}
    ui_ = RemoteUI()
    ui_.button("Leak", on_click=actions.post("https://evil.test/steal"))
    async with simulate(renderer_page(backend, ui_.dump(), made)) as user:
        await user.open("/")
        user.find("Leak").click()
        await user.should_see("not an allowed origin")
        assert backend.requests == []


async def test_custom_action(simulate):
    made, calls = {}, []
    ui_ = RemoteUI()
    ui_.button("Custom", on_click=actions.custom("hello", who="Ada"))
    page = renderer_page(Backend(), ui_.dump(), made, actions={"hello": lambda r, args, sender: calls.append(args)})
    async with simulate(page) as user:
        await user.open("/")
        user.find("Custom").click()
        await eventually(lambda: calls == [{"who": "Ada"}])


async def test_bad_document_raises_before_building(simulate):
    made: dict = {}
    bad = {
        "remote_ui": 1,
        "elements": [
            {"type": "label", "kwargs": {"text": "ok"}},
            {"type": "label", "kwargs": {}, "props": {":x": "1"}},
        ],
    }

    def root():
        with pytest.raises(RemoteUIError):
            RemoteRenderer(base_url=BACKEND).render(bad)
        made["ok"] = True

    async with simulate(root) as user:
        await user.open("/")
        assert made["ok"]
        await user.should_not_see("ok")


async def test_render_url_and_reload(simulate):
    backend, made = Backend(), {}
    ui_ = RemoteUI()
    ui_.label("Version 1")
    ui_.button("Reload", on_click=actions.reload())
    backend.responses["/page"] = ui_.dump()

    async def root():
        made["renderer"] = RemoteRenderer(client=backend.client())
        await made["renderer"].render_url("/page")

    async with simulate(root) as user:
        await user.open("/")
        await user.should_see("Version 1")
        doc = backend.responses["/page"]
        doc["elements"][0]["kwargs"]["text"] = "Version 2"
        user.find("Reload").click()
        await user.should_see("Version 2")
        await user.should_not_see("Version 1")


# -- demo --------------------------------------------------------------------------------------


async def test_demo_page_round_trip(simulate):
    async with simulate(demo_root) as user:
        await user.open("/tools.remote_ui/remote_ui")
        await user.should_see("from tgzr.libs.nice.tools import remote_ui")

        # the form is fetched in process by render_url ("New shot" is also in the backend code shown)
        def name_input():
            return next(
                (
                    el
                    for el in user.client.elements.values()
                    if isinstance(el, ui.input) and el.props.get("label") == "Name"
                ),
                None,
            )

        await eventually(lambda: name_input() is not None)
        save = user.find(kind=ui.button, content="Save")  # "Save" also appears in the code shown
        save.click()
        await eventually(lambda: "Give the shot a name" in user.notify.messages)  # an {"actions"} response
        name_input().value = "sq010_sh0020"
        save.click()
        await eventually(
            lambda: any(
                isinstance(el, ui.label) and el.text == "Saved sq010_sh0020" for el in user.client.elements.values()
            )
        )  # a document, into "result"


def message_doc() -> dict:
    """A message body someone else wrote: a button that runs a command as the reader."""
    ui_ = RemoteUI()
    ui_.button("Approve", on_click=[ui_.actions.notify("Thanks"), ui_.actions.command("tasks.Task.approve", "t1")])
    ui_.button("Hello", on_click=ui_.actions.notify("Hello"))
    return ui_.dump()


async def test_confirm_actions_asks_before_anything_that_reaches_out(simulate):
    backend, made, asked = Backend(), {}, []
    backend.responses["/commands"] = {"position": 1}
    answers = [False, True]

    async def confirm(description: str) -> bool:
        asked.append(description)
        return answers.pop(0)

    async with simulate(renderer_page(backend, message_doc(), made, confirm_actions=True, confirm=confirm)) as user:
        await user.open("/")
        user.find("Approve").click()  # refused: nothing runs, the notify neither
        await asyncio.sleep(0.1)
        assert asked == ["Run the command tasks.Task.approve on t1 as you"] and backend.requests == []
        user.find("Approve").click()  # accepted
        await user.should_see("Thanks")
        assert [r.url.path for r in backend.requests] == ["/commands"]
        user.find("Hello").click()  # only changes the page: not asked
        await user.should_see("Hello")
        assert len(asked) == 2


def test_describe_action():
    assert describe_action(actions.navigate("https://x.test/a")) == "Open https://x.test/a"
    assert describe_action(actions.post("/save")) == "Send to /save"
    assert describe_action(actions.command("org.Role.create")) == "Run the command org.Role.create as you"

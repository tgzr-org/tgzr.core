"""RemoteRenderer: build a remote UI document with NiceGUI and perform its actions."""

from __future__ import annotations

import importlib
import inspect
import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from contextlib import nullcontext
from typing import Any

import httpx
from nicegui import ui
from nicegui.element import Element

from .builder import RemoteUI
from .errors import RemoteUIError
from .schema import check_url, is_document, validate, validate_actions
from .spec import ElementSpec

log = logging.getLogger(__name__)

Headers = Mapping[str, str] | Callable[[], Mapping[str, str] | Awaitable[Mapping[str, str]]]
CustomAction = Callable[..., Any]  # (renderer, args: dict, sender: Element | None) -> Any | Awaitable[Any]

_SPEC_ATTR = "_remote_ui_spec"


def _origin(url: httpx.URL) -> tuple[str, str, int | None]:
    return (url.scheme, url.host, url.port)


_LOCAL_ACTIONS = frozenset({"notify", "set_value", "open", "close", "reload"})


def describe_action(action: Mapping[str, Any]) -> str:
    """What an action does, for the user who confirms it."""
    name = action["action"]
    if name == "navigate":
        return f"Open {action['url']}"
    if name == "command":
        target = f" on {action['aggregate_id']}" if action.get("aggregate_id") else ""
        return f"Run the command {action['command']}{target} as you"
    if name in ("get", "post"):
        return f"{'Read from' if name == 'get' else 'Send to'} {action['url']}"
    if name == "custom":
        return f"Run {action.get('name', 'an action')}"
    return name


async def _confirm_dialog(description: str) -> bool:
    with ui.dialog() as dialog, ui.card().classes("min-w-80").mark("remote-ui-confirm"):
        ui.label("This button will:").classes("font-medium")
        for line in description.splitlines():
            ui.label(f"• {line}").classes("text-sm break-all")
        with ui.row().classes("w-full justify-end"):
            ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat").mark("remote-ui-confirm-cancel")
            ui.button("Do it", on_click=lambda: dialog.submit(True)).props("color=primary").mark("remote-ui-confirm-ok")
    result = await dialog
    dialog.delete()
    return bool(result)


class RemoteRenderer:
    """Render remote UI documents (made by ``RemoteUI.dump()``) in a NiceGUI page, and perform their actions.

    A document is validated whole before anything is built. Actions can only reach the origin of
    ``base_url`` (or of ``client.base_url``) and ``allowed_origins``.

    :param base_url: base of relative ``get``/``post`` URLs, and of ``<base_url>/commands`` where
        ``command`` actions post (default: ``client.base_url``)
    :param client: the ``httpx.AsyncClient`` to use (default: a new one per request)
    :param headers: headers added to each request, or a (possibly async) function returning them,
        e.g. to send a fresh bearer token
    :param allowed_origins: more origins (``"https://host:port"``) that actions may request
    :param catalog: the elements allowed (default: ``RemoteUI.catalog()``; use ``YourUI.catalog()``
        for a RemoteUI subclass)
    :param actions: handlers for ``actions.custom(name, ...)``: ``{name: handler(renderer, args, sender)}``
    :param on_error: called with the exception when an action fails (after a negative notification)
    :param confirm_actions: ask the user before any action that reaches out (navigate, get, post,
        command, custom), naming what it does; for documents someone else wrote (a message's body,
        V3-D45). Actions that only change the page (notify, set_value, open, close) run as is.
    :param confirm: how to ask (default: a dialog): ``async (description) -> bool``
    """

    def __init__(
        self,
        *,
        base_url: str | None = None,
        client: httpx.AsyncClient | None = None,
        headers: Headers | None = None,
        allowed_origins: Iterable[str] = (),
        catalog: Mapping[str, ElementSpec] | None = None,
        actions: Mapping[str, CustomAction] | None = None,
        on_error: Callable[[Exception], Any] | None = None,
        confirm_actions: bool = False,
        confirm: Callable[[str], Awaitable[bool]] | None = None,
    ) -> None:
        self.confirm_actions = confirm_actions
        self.confirm = confirm or _confirm_dialog
        self.client = client
        self.base_url = httpx.URL(base_url) if base_url else (client.base_url if client else None)
        if self.base_url is not None and not str(self.base_url):
            self.base_url = None
        self.headers = headers
        self.catalog: Mapping[str, ElementSpec] = dict(catalog) if catalog is not None else RemoteUI.catalog()
        self.custom_actions: dict[str, CustomAction] = dict(actions or {})
        self.on_error = on_error
        self._origins = {_origin(httpx.URL(o)) for o in allowed_origins}
        if self.base_url is not None and self.base_url.is_absolute_url:
            self._origins.add(_origin(self.base_url))
        self._built: list[Element] = []  # every element built, for marker lookups (dialogs live outside roots)
        self._source: tuple[str, Element] | None = None  # (url, root) of the last render_url

    # -- rendering ---------------------------------------------------------------------------

    def validate(self, doc: Any) -> None:
        """Raise RemoteUIError unless doc can be rendered by this renderer."""
        validate(doc, self.catalog, custom_actions=self.custom_actions)

    def render(self, doc: Any, container: Element | None = None) -> Element:
        """Validate doc, then build it in a new root column (inside ``container``, or the current context)."""
        self.validate(doc)
        with container if container is not None else nullcontext():
            root = ui.column().classes("w-full")
        self._build_into(root, doc["elements"])
        return root

    async def render_url(self, url: str, container: Element | None = None) -> Element:
        """Fetch a document with GET and render it; the ``reload`` action fetches it again."""
        doc = await self._request("GET", url)
        root = self.render(doc, container)
        self._source = (url, root)
        return root

    def _build_into(self, parent: Element, nodes: list[dict[str, Any]]) -> None:
        with parent:
            for node in nodes:
                self._build(node)

    def _build(self, node: dict[str, Any]) -> Element:
        spec = self.catalog[node["type"]]
        factory = _resolve(spec.factory)
        kwargs = dict(node.get("kwargs", {}))
        for key, event_actions in node.get("events", {}).items():
            kwargs[key] = self._handler(event_actions)
        element: Element = factory(**kwargs)
        setattr(element, _SPEC_ATTR, spec)
        self._built.append(element)
        if node.get("classes"):
            element.classes(" ".join(node["classes"]))
        if node.get("style"):
            element.style.update(node["style"])
        if node.get("props"):
            element.props.update(node["props"])
        if node.get("markers"):
            element.mark(*node["markers"])
        if node.get("tooltip"):
            element.tooltip(node["tooltip"])
        if node.get("children"):
            self._build_into(element, node["children"])
        return element

    def _handler(self, event_actions: list[dict[str, Any]]) -> Callable[..., Awaitable[None]]:
        async def handle(e: Any = None) -> None:
            await self.run(event_actions, sender=getattr(e, "sender", None))

        return handle

    # -- actions -----------------------------------------------------------------------------

    async def run(self, actions: list[dict[str, Any]], sender: Element | None = None) -> bool:
        """Perform actions in order; on the first error, notify, call ``on_error`` and stop.

        Returns whether all actions succeeded.
        """
        try:
            validate_actions(actions, "actions", custom_actions=self.custom_actions)
            if self.confirm_actions:
                reaching = [describe_action(a) for a in actions if a["action"] not in _LOCAL_ACTIONS]
                if reaching and not await self.confirm("\n".join(reaching)):
                    return False
            for action in actions:
                await self._perform(action, sender)
        except Exception as e:  # noqa: BLE001  # HTTP, validation, missing target, custom handler…
            self._report(e)
            return False
        return True

    async def _perform(self, action: dict[str, Any], sender: Element | None) -> None:
        name = action["action"]
        if name == "navigate":
            check_url(action["url"], "navigate.url")
            ui.navigate.to(action["url"], new_tab=action.get("new_tab", False))
        elif name == "notify":
            ui.notify(action["message"], **({"type": action["type"]} if "type" in action else {}))
        elif name == "set_value":
            self._value_element(action["marker"]).value = action["value"]
        elif name in ("open", "close"):
            self._value_element(action["marker"]).value = name == "open"
        elif name in ("get", "post"):
            values = {field: self._value_element(marker).value for field, marker in action.get("values", {}).items()}
            if name == "get":
                data = await self._request("GET", action["url"], params={**action.get("params", {}), **values})
            else:
                data = await self._request("POST", action["url"], json={**action.get("json", {}), **values})
            await self._handle_response(data, action.get("target"), sender)
        elif name == "command":
            values = {field: self._value_element(marker).value for field, marker in action.get("values", {}).items()}
            envelope = {
                "command": action["command"],
                "aggregate_id": action.get("aggregate_id"),
                "expected_version": action.get("expected_version"),
                "payload": {**action.get("payload", {}), **values},
            }
            data = await self._request("POST", self._commands_url(), json=envelope)
            await self._handle_response(data, action.get("target"), sender)
        elif name == "reload":
            if self._source is None or self._source[1].is_deleted:
                raise RemoteUIError("reload: nothing was rendered with render_url")
            url, root = self._source
            doc = await self._request("GET", url)
            self.validate(doc)
            root.clear()
            self._build_into(root, doc["elements"])
        elif name == "custom":
            result = self.custom_actions[action["name"]](self, action["args"], sender)
            if inspect.isawaitable(result):
                await result

    async def _handle_response(self, data: Any, target: str | None, sender: Element | None) -> None:
        if is_document(data):
            if target is None:
                raise RemoteUIError("the response is a document but the action has no target")
            container = self.find(target)
            spec: ElementSpec | None = getattr(container, _SPEC_ATTR, None)
            if spec is None or not spec.container:
                raise RemoteUIError(f"target {target!r} is not a container")
            self.validate(data)
            container.clear()
            self._build_into(container, data["elements"])
        elif isinstance(data, dict) and "actions" in data:
            validate_actions(data["actions"], "response.actions", custom_actions=self.custom_actions)
            for action in data["actions"]:
                await self._perform(action, sender)

    def find(self, marker: str) -> Element:
        """The single rendered element marked ``marker`` (an error if none or several)."""
        self._built = [element for element in self._built if not element.is_deleted]
        found = [element for element in self._built if marker in element._markers]  # noqa: SLF001
        if not found:
            raise RemoteUIError(f"no element marked {marker!r}")
        if len(found) > 1:
            raise RemoteUIError(f"{len(found)} elements are marked {marker!r}")
        return found[0]

    def _value_element(self, marker: str) -> Any:
        element = self.find(marker)
        spec: ElementSpec | None = getattr(element, _SPEC_ATTR, None)
        if spec is None or not spec.value:
            raise RemoteUIError(f"the element marked {marker!r} has no value")
        return element

    # -- HTTP --------------------------------------------------------------------------------

    def _url(self, url: str) -> httpx.URL:
        check_url(url, "url")
        target = httpx.URL(url)
        if not target.is_absolute_url:
            if self.base_url is None:
                raise RemoteUIError(f"relative URL {url!r} needs a base_url")
            target = self.base_url.join(url)
        if _origin(target) not in self._origins:
            raise RemoteUIError(f"{target.scheme}://{target.host} is not an allowed origin")
        return target

    def _commands_url(self) -> str:
        """``<base_url>/commands``: where ``command`` actions post their envelope."""
        if self.base_url is None:
            raise RemoteUIError("a command action needs a base_url (the org's API)")
        path = self.base_url.path.rstrip("/") + "/commands"
        return str(self.base_url.copy_with(path=path, query=None, fragment=None))

    async def _headers(self) -> dict[str, str]:
        if self.headers is None:
            return {}
        headers = self.headers() if callable(self.headers) else self.headers
        if inspect.isawaitable(headers):
            headers = await headers
        return dict(headers)  # type: ignore[arg-type]

    async def _request(self, method: str, url: str, **kwargs: Any) -> Any:
        target = self._url(url)
        headers = await self._headers()
        if self.client is not None:
            response = await self.client.request(method, target, headers=headers, **kwargs)
        else:
            async with httpx.AsyncClient() as client:
                response = await client.request(method, target, headers=headers, **kwargs)
        if response.is_error and response.headers.get("content-type", "").startswith("application/problem+json"):
            raise RemoteUIError(_problem_message(response))
        response.raise_for_status()
        if not response.content:
            return None
        return response.json()

    def _report(self, error: Exception) -> None:
        log.warning("remote UI action failed: %s", error)
        try:
            ui.notify(f"Action failed: {error}", type="negative")
        except RuntimeError:
            pass  # no client context (e.g. called from outside a page)
        if self.on_error is not None:
            self.on_error(error)


def _problem_message(response: httpx.Response) -> str:
    """The ``detail`` of a problem+json error (its ``title``, or the status, when it has none)."""
    try:
        problem = response.json()
    except ValueError:
        problem = None
    if isinstance(problem, dict):
        for key in ("detail", "title"):
            if isinstance(problem.get(key), str) and problem[key]:
                return problem[key]
    return f"HTTP {response.status_code}"


def _resolve(path: str) -> Callable[..., Element]:
    module_name, _, attribute = path.rpartition(".")
    if module_name == "nicegui.ui":
        return getattr(ui, attribute)
    return getattr(importlib.import_module(module_name), attribute)

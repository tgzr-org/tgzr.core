"""Validation of remote UI documents, shared by the builder (``dump``) and the renderer (``render``).

The renderer never trusts a document: everything that reaches NiceGUI is checked here first.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from typing import Any

from .errors import RemoteUIError
from .spec import ElementSpec

FORMAT_VERSION = 1

NODE_KEYS = {"type", "kwargs", "events", "classes", "style", "props", "markers", "tooltip", "children"}
FORBIDDEN_KWARGS = {"sanitize"}  # never let a document turn off NiceGUI's HTML sanitizing

# NiceGUI evaluates props named ":x" as JavaScript, and Vue treats "@x", "v-x", "#x" and "on*" specially.
PROP_KEY = re.compile(r"^[a-z][a-z0-9-]*$")
STYLE_KEY = re.compile(r"^-?[a-z][a-z-]*$")
STYLE_BAD_VALUE = re.compile(r"url\(|expression\(|javascript:|[<>{};]", re.IGNORECASE)
CLASS_NAME = re.compile(r"^[\w:/.\[\]%#-]+$")
MARKER = re.compile(r"^[A-Za-z_][\w.-]*$")
# "<ns>.<Aggregate>.<command>", as tgzr.orgs.contract.envelopes.COMMAND_NAME_PATTERN
_SEGMENT = r"[A-Za-z_][A-Za-z0-9_]*"
COMMAND_NAME = re.compile(rf"^{_SEGMENT}(?:\.{_SEGMENT}){{2,}}$")
SCHEME = re.compile(r"^([a-zA-Z][a-zA-Z0-9+.-]*):")

NOTIFY_TYPES = {"positive", "negative", "warning", "info", "ongoing"}

# action name -> {field: (required, check)}
_STR, _BOOL, _DICT, _ANY = "str", "bool", "dict", "any"
ACTION_FIELDS: dict[str, dict[str, tuple[bool, str]]] = {
    "navigate": {"url": (True, "url"), "new_tab": (False, _BOOL)},
    "get": {"url": (True, "url"), "params": (False, _DICT), "values": (False, "values"), "target": (False, "marker")},
    "post": {"url": (True, "url"), "json": (False, _DICT), "values": (False, "values"), "target": (False, "marker")},
    "command": {
        "command": (True, "command_name"),
        "aggregate_id": (False, "aggregate_id"),
        "expected_version": (False, "version"),
        "payload": (False, _DICT),
        "values": (False, "values"),
        "target": (False, "marker"),
    },
    "notify": {"message": (True, _STR), "type": (False, "notify_type")},
    "set_value": {"marker": (True, "marker"), "value": (True, _ANY)},
    "open": {"marker": (True, "marker")},
    "close": {"marker": (True, "marker")},
    "reload": {},
    "custom": {"name": (True, _STR), "args": (True, _DICT)},
}


def check_json(value: Any, path: str) -> None:
    """Raise unless value is made of JSON types only (dict keys must be strings)."""
    if value is None or isinstance(value, (str, bool, int, float)):
        return
    if isinstance(value, (list, tuple)):
        for i, item in enumerate(value):
            check_json(item, f"{path}[{i}]")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise RemoteUIError(f"{path}: keys must be strings, not {key!r}")
            check_json(item, f"{path}.{key}")
        return
    raise RemoteUIError(f"{path}: {type(value).__name__} is not JSON (no code or objects in a remote UI)")


def check_url(url: Any, path: str, *, data_image: bool = False) -> None:
    """Relative URLs and http(s) URLs only (and data:image/ when allowed)."""
    if not isinstance(url, str):
        raise RemoteUIError(f"{path}: a URL must be a string")
    stripped = "".join(url.split()).lower()  # browsers ignore whitespace inside schemes
    match = SCHEME.match(stripped)
    if match is None:
        return
    scheme = match.group(1)
    if scheme in ("http", "https"):
        return
    if (
        scheme == "data"
        and data_image
        and stripped.startswith("data:image/")
        and not stripped.startswith("data:image/svg")
    ):
        return
    raise RemoteUIError(f"{path}: URL scheme {scheme!r} is not allowed")


def check_marker(marker: Any, path: str) -> None:
    if not isinstance(marker, str) or not MARKER.match(marker):
        raise RemoteUIError(f"{path}: {marker!r} is not a valid marker")


def _check_field(kind: str, value: Any, path: str) -> None:
    if kind == _STR and not isinstance(value, str):
        raise RemoteUIError(f"{path}: must be a string")
    elif kind == _BOOL and not isinstance(value, bool):
        raise RemoteUIError(f"{path}: must be a boolean")
    elif kind == _DICT:
        if not isinstance(value, dict):
            raise RemoteUIError(f"{path}: must be an object")
        check_json(value, path)
    elif kind == _ANY:
        check_json(value, path)
    elif kind == "url":
        check_url(value, path)
    elif kind == "marker":
        check_marker(value, path)
    elif kind == "notify_type" and value not in NOTIFY_TYPES:
        raise RemoteUIError(f"{path}: must be one of {sorted(NOTIFY_TYPES)}")
    elif kind == "command_name" and not (isinstance(value, str) and COMMAND_NAME.match(value)):
        raise RemoteUIError(
            f"{path}: {value!r} is not a command name: write it '<ns>.<Aggregate>.<command>', "
            "for example 'tasks.Assignment.complete'"
        )
    elif kind == "aggregate_id" and value is not None and not isinstance(value, str):
        raise RemoteUIError(f"{path}: must be a string, or null for a creating command")
    elif kind == "version" and (not isinstance(value, int) or isinstance(value, bool) or value < 0):
        raise RemoteUIError(f"{path}: must be an integer >= 0")
    elif kind == "values":
        if not isinstance(value, dict):
            raise RemoteUIError(f"{path}: must be an object {{field: marker}}")
        for field, marker in value.items():
            check_marker(marker, f"{path}.{field}")


def validate_action(action: Any, path: str, *, custom_actions: Collection[str] | None = None) -> None:
    """Raise unless action is one of the known actions with valid fields.

    ``custom_actions``: the custom action names the renderer can perform (``None``: any, as on the
    builder side, which does not know the renderer's handlers).
    """
    if not isinstance(action, dict):
        raise RemoteUIError(
            f"{path}: an action must be an object made by the actions module, not {type(action).__name__}"
        )
    name = action.get("action")
    if name not in ACTION_FIELDS:
        raise RemoteUIError(f"{path}: unknown action {name!r}")
    fields = ACTION_FIELDS[name]
    for key in action:
        if key != "action" and key not in fields:
            raise RemoteUIError(f"{path}: unknown field {key!r} for action {name!r}")
    for key, (required, kind) in fields.items():
        if key not in action:
            if required:
                raise RemoteUIError(f"{path}: action {name!r} needs {key!r}")
            continue
        _check_field(kind, action[key], f"{path}.{key}")
    if name == "custom" and custom_actions is not None and action["name"] not in custom_actions:
        raise RemoteUIError(f"{path}: no handler for custom action {action['name']!r}")


def validate_actions(actions: Any, path: str, *, custom_actions: Collection[str] | None = None) -> None:
    if not isinstance(actions, list) or not actions:
        raise RemoteUIError(f"{path}: must be a non-empty list of actions")
    for i, action in enumerate(actions):
        validate_action(action, f"{path}[{i}]", custom_actions=custom_actions)


def validate_node(
    node: Any,
    catalog: Mapping[str, ElementSpec],
    path: str,
    *,
    children: bool = True,
    custom_actions: Collection[str] | None = None,
) -> None:
    """Raise unless node is a valid element (and, with ``children``, so are its descendants)."""
    if not isinstance(node, dict):
        raise RemoteUIError(f"{path}: an element must be an object")
    unknown = set(node) - NODE_KEYS
    if unknown:
        raise RemoteUIError(f"{path}: unknown keys {sorted(unknown)}")
    spec = catalog.get(node.get("type"))  # type: ignore[arg-type]
    if spec is None:
        raise RemoteUIError(f"{path}: unknown element type {node.get('type')!r}")
    path = f"{path}<{spec.name}>"

    kwargs = node.get("kwargs", {})
    if not isinstance(kwargs, dict):
        raise RemoteUIError(f"{path}.kwargs: must be an object")
    for key, value in kwargs.items():
        if key in FORBIDDEN_KWARGS:
            raise RemoteUIError(f"{path}.kwargs.{key}: not allowed")
        if key not in spec.params or key in spec.events:
            raise RemoteUIError(f"{path}.kwargs.{key}: not a parameter of {spec.name}")
        check_json(value, f"{path}.kwargs.{key}")
        if key in spec.url_params:
            check_url(value, f"{path}.kwargs.{key}", data_image=spec.name == "image")

    events = node.get("events", {})
    if not isinstance(events, dict):
        raise RemoteUIError(f"{path}.events: must be an object")
    for key, actions in events.items():
        if key not in spec.events:
            raise RemoteUIError(f"{path}.events.{key}: not an event of {spec.name}")
        validate_actions(actions, f"{path}.events.{key}", custom_actions=custom_actions)

    classes = node.get("classes", [])
    if not isinstance(classes, list):
        raise RemoteUIError(f"{path}.classes: must be a list")
    for name in classes:
        if not isinstance(name, str) or not CLASS_NAME.match(name):
            raise RemoteUIError(f"{path}.classes: {name!r} is not a valid class name")

    style = node.get("style", {})
    if not isinstance(style, dict):
        raise RemoteUIError(f"{path}.style: must be an object")
    for key, value in style.items():
        if not STYLE_KEY.match(key):
            raise RemoteUIError(f"{path}.style: {key!r} is not a valid property")
        if not isinstance(value, str) or STYLE_BAD_VALUE.search(value):
            raise RemoteUIError(f"{path}.style.{key}: value {value!r} is not allowed")

    props = node.get("props", {})
    if not isinstance(props, dict):
        raise RemoteUIError(f"{path}.props: must be an object")
    for key, value in props.items():
        if not PROP_KEY.match(key) or key.startswith(("on", "v-")):
            raise RemoteUIError(f"{path}.props: {key!r} is not an allowed prop name")
        if key in FORBIDDEN_KWARGS:
            raise RemoteUIError(f"{path}.props.{key}: not allowed")
        if value is not None and not isinstance(value, (str, bool, int, float)):
            raise RemoteUIError(f"{path}.props.{key}: must be a string, number or boolean")
        if isinstance(value, str) and key in ("href", "src", "to"):
            check_url(value, f"{path}.props.{key}")

    markers = node.get("markers", [])
    if not isinstance(markers, list):
        raise RemoteUIError(f"{path}.markers: must be a list")
    for i, marker in enumerate(markers):
        check_marker(marker, f"{path}.markers[{i}]")

    tooltip = node.get("tooltip")
    if tooltip is not None and not isinstance(tooltip, str):
        raise RemoteUIError(f"{path}.tooltip: must be a string")

    kids = node.get("children", [])
    if not isinstance(kids, list):
        raise RemoteUIError(f"{path}.children: must be a list")
    if kids and not spec.container:
        raise RemoteUIError(f"{path}: {spec.name} cannot have children")
    if children:
        for i, child in enumerate(kids):
            validate_node(child, catalog, f"{path}.children[{i}]", custom_actions=custom_actions)


def is_document(data: Any) -> bool:
    return isinstance(data, dict) and "remote_ui" in data


def validate(doc: Any, catalog: Mapping[str, ElementSpec], *, custom_actions: Collection[str] | None = None) -> None:
    """Raise RemoteUIError unless doc is a valid remote UI document for this catalog."""
    if not is_document(doc):
        raise RemoteUIError("not a remote UI document (no 'remote_ui' version)")
    if doc["remote_ui"] != FORMAT_VERSION:
        raise RemoteUIError(f"unsupported remote UI version {doc['remote_ui']!r} (supported: {FORMAT_VERSION})")
    unknown = set(doc) - {"remote_ui", "elements"}
    if unknown:
        raise RemoteUIError(f"unknown document keys {sorted(unknown)}")
    elements = doc.get("elements")
    if not isinstance(elements, list):
        raise RemoteUIError("elements: must be a list")
    for i, node in enumerate(elements):
        validate_node(node, catalog, f"elements[{i}]", custom_actions=custom_actions)

"""ElementSpec and the @element decorator that turns a typed RemoteUI method into a catalog entry."""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar

from .errors import RemoteUIError

F = TypeVar("F", bound=Callable[..., Any])


@dataclass(frozen=True)
class ElementSpec:
    """What a document may say about one element type, and how the renderer builds it."""

    name: str  # the type in documents, e.g. "label"
    factory: str  # dotted path resolved by the renderer only, e.g. "nicegui.ui.label"
    params: tuple[str, ...]  # allowed kwargs (events included), in positional order
    events: tuple[str, ...] = ()  # the on_* params: they take actions
    container: bool = False  # accepts children (`with ...:`) and can be an action target
    value: bool = False  # has a .value that actions can read (values=) and write (set_value)
    url_params: tuple[str, ...] = ()  # params checked as safe URLs


def element(
    factory: str, *, container: bool = False, value: bool = False, url_params: tuple[str, ...] = ()
) -> Callable[[F], F]:
    """Declare a RemoteUI method as an element.

    The method's signature is the contract: its parameter names are the allowed kwargs, and
    the ``on_*`` ones take actions. Its body is never run. A call records only the arguments
    actually passed, so the renderer keeps the factory's own defaults.
    """

    def decorate(method: F) -> F:
        signature = inspect.signature(method)
        params = tuple(name for name in signature.parameters if name != "self")
        spec = ElementSpec(
            name=method.__name__,
            factory=factory,
            params=params,
            events=tuple(name for name in params if name.startswith("on_")),
            container=container,
            value=value,
            url_params=url_params,
        )

        @functools.wraps(method)
        def record(self: Any, *args: Any, **kwargs: Any) -> Any:
            try:
                bound = signature.bind(self, *args, **kwargs)
            except TypeError as e:
                raise RemoteUIError(f"{spec.name}(): {e}") from None
            arguments = dict(bound.arguments)
            arguments.pop("self")
            return self._add(spec, arguments)

        record.__remote_ui_spec__ = spec  # type: ignore[attr-defined]
        return record  # type: ignore[return-value]

    return decorate

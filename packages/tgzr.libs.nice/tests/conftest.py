"""Run NiceGUI pages in process with its user simulation."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable

import pytest
from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation


@pytest.fixture
def simulate() -> Callable[[Callable[[], None]], AsyncIterator[User]]:
    """``async with simulate(root) as user:`` serves ``root`` for every path."""
    return user_simulation

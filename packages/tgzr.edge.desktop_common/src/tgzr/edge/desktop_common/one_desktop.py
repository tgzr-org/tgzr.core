"""One desktop per home, whatever its window (Qt or Rust): the first one holds
``<home>/desktop/desktop.lock``; a second one shows the first and ends."""

from __future__ import annotations

import sys
import urllib.parse
from collections.abc import Callable
from typing import Any

from filelock import FileLock, Timeout

from .cli import DesktopOptions, allow_foreground

__all__ = ["hand_over", "run_one_desktop"]


def hand_over(opts: DesktopOptions, client: Any) -> int:
    """The desktop is already open for this home: show it (at the link or org, if any)."""
    link = opts.raw_link or (f"tgzr://{urllib.parse.urlsplit(opts.org).netloc}" if opts.org else "")
    allow_foreground()
    if not client.desktop_open(link):
        print("tgzr: the desktop is already open for this home", file=sys.stderr)
    return 0


def run_one_desktop(opts: DesktopOptions, client: Any, show: Callable[[], int]) -> int:
    """``show()`` (it opens the window and returns when TGZR quits) with the home's desktop
    lock held; or :func:`hand_over` to the desktop that holds it."""
    (opts.home / "desktop").mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(opts.home / "desktop" / "desktop.lock"), timeout=0)
    try:
        lock.acquire()
    except Timeout:
        return hand_over(opts, client)
    try:
        return show()
    finally:
        lock.release()

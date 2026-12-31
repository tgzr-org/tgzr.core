"""Real clicks and keys, for what web engines only allow after one. They act on the whole
screen, so only where TGZR_TEST_INPUT is set: a virtual screen or a build machine."""

import ctypes
import os
import sys
import time

ALLOWED = bool(os.environ.get("TGZR_TEST_INPUT"))
KEYS = {"enter": (0x0D, 0xFF0D), "escape": (0x1B, 0xFF1B)}  # Windows' and X11's


def click_centre():
    if sys.platform == "win32":
        user = ctypes.windll.user32
        user.SetCursorPos(user.GetSystemMetrics(0) // 2, user.GetSystemMetrics(1) // 2)
        time.sleep(0.2)
        user.mouse_event(2, 0, 0, 0, 0)
        user.mouse_event(4, 0, 0, 0, 0)
        return
    x, test, display = _x11()
    test.XTestFakeMotionEvent(display, -1, x.XDisplayWidth(display, 0) // 2, x.XDisplayHeight(display, 0) // 2, 0)
    x.XSync(display, 0)
    time.sleep(0.2)
    test.XTestFakeButtonEvent(display, 1, 1, 0)
    test.XTestFakeButtonEvent(display, 1, 0, 0)
    x.XCloseDisplay(display)


def press(key):
    if sys.platform == "win32":
        user = ctypes.windll.user32
        user.keybd_event(KEYS[key][0], 0, 0, 0)
        user.keybd_event(KEYS[key][0], 0, 2, 0)
        return
    x, test, display = _x11()
    x.XSetInputFocus(display, 1, 1, 0)  # to the window under the pointer: there may be no window manager
    x.XSync(display, 0)
    code = x.XKeysymToKeycode(display, KEYS[key][1])
    test.XTestFakeKeyEvent(display, code, 1, 0)
    test.XTestFakeKeyEvent(display, code, 0, 0)
    x.XCloseDisplay(display)


def _x11():
    x, test = ctypes.CDLL("libX11.so.6"), ctypes.CDLL("libXtst.so.6")
    x.XOpenDisplay.restype = ctypes.c_void_p
    display = ctypes.c_void_p(x.XOpenDisplay(None))
    return x, test, display

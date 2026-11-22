"""Fixes for NiceGUI pages shown in a native window (pywebview).

Call :func:`prepare_native_window` once, before ``webview.start()``.
"""

from __future__ import annotations

import logging
import sys

log = logging.getLogger("tgzr.libs.nice.native")


def prepare_native_window() -> None:
    """Make the page's permission requests safe in pywebview's Qt window
    (the one used on Linux), and let the page use the clipboard.

    A page asking for a permission (``ui.clipboard.write`` asks for the
    clipboard) reaches pywebview's ``onFeaturePermissionRequested``, which
    answers with a plain integer. PyQt6 only takes the enum there: the call
    raises ``TypeError`` inside a Qt slot, and PyQt6 then aborts the whole
    process. This replaces that handler: the clipboard and what pywebview
    already granted (microphone, camera) are granted, anything else is
    denied, with the enum values.

    Does nothing on other platforms, without the Qt backend, or when
    pywebview's internals are not as expected (logged)."""
    if not sys.platform.startswith("linux"):
        return
    try:
        from webview.platforms import qt
    except Exception as e:  # noqa: BLE001 - no Qt backend: pywebview picks another one, or fails with its own message
        log.debug("pywebview's Qt backend is not available: %s", e)
        return
    page_class = getattr(getattr(qt, "BrowserView", None), "WebPage", None)
    web_page = getattr(qt, "QWebPage", None)
    if page_class is None or web_page is None or not hasattr(page_class, "onFeaturePermissionRequested"):
        log.warning("pywebview's Qt window is not as expected: permission requests are left to pywebview")
        return
    features = web_page.Feature
    policy = web_page.PermissionPolicy
    granted = {
        getattr(features, name)
        for name in (
            "ClipboardReadWrite",
            "ClipboardSanitizedWrite",
            "MediaAudioCapture",
            "MediaVideoCapture",
            "MediaAudioVideoCapture",
        )
        if hasattr(features, name)
    }

    def on_feature_permission_requested(self, url, feature) -> None:  # noqa: ANN001 - Qt slot
        answer = policy.PermissionGrantedByUser if feature in granted else policy.PermissionDeniedByUser
        self.setFeaturePermission(url, feature, answer)

    page_class.onFeaturePermissionRequested = on_feature_permission_requested

"""The native window's permission handler (pywebview's Qt backend)."""

from __future__ import annotations

import sys

import pytest
from tgzr.libs.nice.tools.native import prepare_native_window


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the Qt window is the Linux one")
def test_permission_requests_are_answered_with_enums_and_the_clipboard_is_granted():
    qt = pytest.importorskip("webview.platforms.qt")
    prepare_native_window()
    features, policy = qt.QWebPage.Feature, qt.QWebPage.PermissionPolicy
    answers = []

    class Page:
        def setFeaturePermission(self, url, feature, answer):  # noqa: N802 - Qt's name
            answers.append((feature, answer))

    handler = qt.BrowserView.WebPage.onFeaturePermissionRequested
    for feature in (features.ClipboardReadWrite, features.MediaAudioCapture, features.Geolocation):
        handler(Page(), "http://127.0.0.1", feature)
    assert answers == [
        (features.ClipboardReadWrite, policy.PermissionGrantedByUser),
        (features.MediaAudioCapture, policy.PermissionGrantedByUser),
        (features.Geolocation, policy.PermissionDeniedByUser),
    ]

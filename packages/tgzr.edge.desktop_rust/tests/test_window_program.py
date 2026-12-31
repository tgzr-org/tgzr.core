"""The window's program itself, on a screen (a virtual one will do), with two orgs' pages that
try what a hostile org could try. Skipped where there is no program: TGZR_DESKTOP_WINDOW names it."""

from __future__ import annotations

import ctypes
import http.server
import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest
import real_input
from tgzr.edge.desktop_rust import program

needs_input = pytest.mark.skipif(not real_input.ALLOWED, reason="acts on the whole screen: TGZR_TEST_INPUT=1")

try:
    PROGRAM: Path | None = program.find_program()
except program.CannotShow:
    PROGRAM = None
SCREEN = sys.platform == "win32" or bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
pytestmark = [
    pytest.mark.skipif(PROGRAM is None, reason="the window's program is not built"),
    pytest.mark.skipif(not SCREEN, reason="no screen"),
]

PAGE = """<!doctype html><title>%(me)s</title><h1>%(me)s</h1><p id=p>text of %(me)s</p>
<script>
const say = (k, v) => fetch('/report', {method: 'POST', body: JSON.stringify({[k]: v})});
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const late = () => wait(2500).then(() => { throw 'no answer'; });
const attempt = async (k, f) => { try { await say(k, 'ALLOWED ' + JSON.stringify(await Promise.race([f(), late()]))); } catch (e) { await say(k, 'refused'); } };
(async () => {
  const t = window.__TAURI_INTERNALS__;
  for (const c of ['panel', 'plugin:window|close', 'plugin:webview|create_webview', 'plugin:app|version', 'plugin:event|listen'])
    await attempt('ipc ' + c, () => t.invoke(c, {data: {do: 'quit'}, event: 'x', target: {kind: 'Any'}, handler: 1}));
  localStorage.setItem('k', '%(me)s');
  await say('storage', localStorage.getItem('k'));
  await attempt('camera', () => navigator.mediaDevices.getUserMedia({video: true}).then(() => 1));
  await attempt('position', () => new Promise((ok, no) => navigator.geolocation.getCurrentPosition(() => ok(1), no, {timeout: 2000})));
  for (const address of ['%(other)s/frame', 'http://localhost:%(port)s/frame', '/frame']) {
    const f = document.createElement('iframe');
    f.allow = 'clipboard-read; clipboard-write';
    f.src = address;
    document.body.append(f);
  }
  location.href = '%(other)s/stolen';
  await wait(800);
  location.href = 'file:///etc/passwd';
  await wait(300);
  location.href = 'https://example.org/same-window';
  await wait(500);
  await say('end', location.host);
})();
</script>"""

# After a real click: what engines do not allow a page by itself.
CLICKS = """<!doctype html><title>clicks</title><body style="margin:0;height:100vh;background:#246">
<script>
const say = (k, v) => fetch('/report', {method: 'POST', body: JSON.stringify({[k]: v})});
let clicks = 0;
document.onclick = async () => {
  clicks += 1;
  if (clicks === 1) {
    window.open('https://example.org/new-window');
    try {
      await navigator.clipboard.writeText('copied by the page');
      await say('clipboard', await navigator.clipboard.readText());
    } catch (e) { await say('clipboard', String(e)); }
  } else {
    document.onfullscreenchange = () => setTimeout(() => say(document.fullscreenElement ? 'full' : 'back', innerWidth), 700);
    await say('before', innerWidth);
    try { await document.documentElement.requestFullscreen(); }
    catch (e) { await say('no full screen', String(e)); }
  }
};
say('clicks ready', 1);
</script>"""
# Says that it runs, to its own client: a page can send requests anywhere (an image does), what must
# not happen is that a foreign one is loaded.
RUNS = "<!doctype html><p>plain</p><script>fetch('/ran?' + location.pathname, {method: 'POST', body: '{}'})</script>"
DOWNLOAD = "<!doctype html><title>download</title><a id=a href=/file download>x</a><script>a.click()</script>"


class Client:
    """An org's client: its page, and what it was asked and told."""

    def __init__(self, me):
        self.me, self.other = me, ""
        self.reports, self.cookies, self.asked = {}, set(), []
        client = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def answer(self, body=b"", kind="text/html", **headers):
                self.send_response(200)
                self.send_header("content-type", kind)
                self.send_header("content-length", str(len(body)))
                for k, v in headers.items():
                    self.send_header(k.replace("_", "-"), v)
                self.end_headers()
                self.wfile.write(body)

            def note(self):
                client.asked.append((self.path, self.headers.get("host")))
                own = self.headers.get("origin") == client.origin  # its own page's: not another org's request
                if own and (cookie := self.headers.get("cookie")):
                    client.cookies.update(c.split("=")[0].strip() for c in cookie.split(";"))

            def do_GET(self):  # noqa: N802
                self.note()
                if self.path == "/file":
                    self.answer(
                        b"hello", "application/octet-stream", content_disposition=f"attachment; filename={me}.txt"
                    )
                elif self.path == "/":
                    page = PAGE % {"me": me, "other": client.other, "port": client.port}
                    self.answer(page.encode(), set_cookie=f"private_{me}=1")
                elif self.path in ("/clicks", "/download"):
                    self.answer((CLICKS if self.path == "/clicks" else DOWNLOAD).encode())
                else:
                    self.answer(RUNS.encode())

            def do_POST(self):  # noqa: N802
                self.note()
                client.reports.update(json.loads(self.rfile.read(int(self.headers["content-length"]))))
                self.answer()

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.origin = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


class Window:
    """The running program and its events."""

    def __init__(self, tmp):
        self.events, self.tmp = [], tmp
        assert PROGRAM is not None
        self.program = program.Program(PROGRAM, self.events.append, downloads=tmp / "downloads")
        self.send = self.program.send

    def wait(self, test, seconds=25.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if found := test():
                return found
            time.sleep(0.05)
        return None

    def event(self, kind, seconds=25.0, **fields):
        return self.wait(
            lambda: [e for e in self.events if e["event"] == kind and fields.items() <= e.items()], seconds
        )

    def page(self, client, window="main", path="/"):
        name = f"page-{window}-{client.me}"
        self.send({"do": "page", "page": name, "window": window, "url": f"{client.origin}{path}", "origin": client.origin,
                   "profile": str(self.tmp / "profiles" / client.me)})  # fmt: skip
        self.send({"do": "layout", "window": window, "panel": "rail", "page": name})
        return name


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    """The program after both orgs' pages did all they try."""
    tmp = tmp_path_factory.mktemp("window")
    alpha, beta = Client("alpha"), Client("beta")
    alpha.other, beta.other = beta.origin, alpha.origin
    w = Window(tmp)
    assert w.event("started"), w.events
    w.send({"do": "window", "window": "main", "title": "TGZR", "width": 900, "height": 600})
    w.send({"do": "show", "window": "main"})
    assert w.event("panel", window="main"), w.events  # "ready": TGZR's own page may call
    for client in (alpha, beta):
        w.page(client)
        assert w.wait(lambda c=client: "end" in c.reports), (client.reports, w.events)
    yield w, alpha, beta
    w.program.close()
    assert w.program.process.returncode == 0
    assert not (tmp / "downloads").exists()  # nothing is left behind


def both(ran):
    _w, alpha, beta = ran
    return [(alpha, beta), (beta, alpha)]


def test_the_programs_functions_are_refused_to_org_pages(ran):
    for client, _ in both(ran):
        calls = {k: v for k, v in client.reports.items() if k.startswith("ipc ")}
        assert len(calls) == 5 and set(calls.values()) == {"refused"}, calls
    window = ran[0]
    assert [e for e in window.events if e["event"] == "panel"] == [
        {"event": "panel", "window": "main", "data": {"do": "ready"}}
    ]


def test_an_org_gets_no_cookie_of_another(ran):
    for client, other in both(ran):
        assert client.cookies == {f"private_{client.me}"}, other.me
        assert client.reports["storage"] == client.me


def test_a_page_stays_in_its_client(ran):
    window = ran[0]
    for client, other in both(ran):
        assert client.reports["end"] == client.origin.removeprefix("http://")
        assert "/ran?/stolen" not in [path for path, _ in client.asked]
        assert window.event("outside", page=f"page-main-{client.me}", url=f"{other.origin}/stolen")
        assert window.event("outside", page=f"page-main-{client.me}", url="https://example.org/same-window")


def test_no_frame_of_another_address(ran):
    for client, _ in both(ran):
        framed = [host for path, host in client.asked if path == "/ran?/frame"]
        assert framed == [client.origin.removeprefix("http://")]  # its own; "localhost" is another


def test_no_camera_and_no_position(ran):
    for client, _ in both(ran):
        assert client.reports["camera"] == client.reports["position"] == "refused"


def test_the_window_survives_and_tells_its_state(ran):
    window = ran[0]
    window.events.clear()
    window.send({"do": "hide", "window": "main"})
    assert window.event("state", window="main", visible=False)
    window.send({"do": "show", "window": "main"})
    assert window.event("state", window="main", visible=True, minimized=False)


def fullscreen_works():
    """Not before WebKitGTK 2.52: 2.50.4 stops the program, so it offers pages no full screen."""
    if sys.platform != "linux":
        return True
    webkit = ctypes.CDLL("libwebkit2gtk-4.1.so.0")
    return (webkit.webkit_get_major_version(), webkit.webkit_get_minor_version()) >= (2, 52)


@needs_input
def test_after_a_click_new_windows_go_outside_and_the_clipboard_works(ran):
    window, alpha, _ = ran
    name = window.page(alpha, path="/clicks")
    assert window.wait(lambda: "clicks ready" in alpha.reports)
    time.sleep(0.5)
    real_input.click_centre()
    assert window.event("outside", page=name, url="https://example.org/new-window"), (alpha.reports, window.events)
    assert window.wait(lambda: "clipboard" in alpha.reports)
    assert alpha.reports["clipboard"] == "copied by the page"
    real_input.click_centre()
    if not fullscreen_works():
        assert window.wait(lambda: "no full screen" in alpha.reports), alpha.reports
        assert window.program.process.poll() is None
        return
    assert window.wait(lambda: "full" in alpha.reports), alpha.reports
    assert alpha.reports["full"] > alpha.reports["before"]  # the rail made room
    real_input.press("escape")
    assert window.wait(lambda: "back" in alpha.reports)
    assert alpha.reports["back"] == alpha.reports["before"]


@needs_input
def test_a_download_asks_where_to_go(ran):
    window, alpha, _ = ran
    waiting = window.tmp / "downloads"
    window.page(alpha, path="/download")
    assert window.wait(lambda: list(waiting.glob("*/alpha.txt"))), window.events
    for _ in range(10):  # when the dialog is there
        time.sleep(1.5)
        real_input.press("enter")
        if any(e["event"] == "saved" for e in window.events):
            break
    [saved] = window.event("saved", seconds=2) or [None]
    assert saved is not None, window.events
    assert Path(saved["path"]).name == "alpha.txt" and Path(saved["path"]).read_bytes() == b"hello"
    Path(saved["path"]).unlink()
    assert window.wait(lambda: not list(waiting.iterdir()))


def test_a_page_name_with_rights_and_a_foreign_address_are_refused(ran):
    window, alpha, beta = ran
    window.events.clear()
    more = {"do": "page", "window": "main", "profile": str(window.tmp / "p"), "origin": alpha.origin}
    window.send({**more, "page": "panel-x", "url": f"{alpha.origin}/"})
    window.send({**more, "page": "page-main-x", "url": f"{beta.origin}/"})
    assert window.event("failed", page="panel-x") and window.event("failed", page="page-main-x")


def test_only_web_addresses_and_folders_are_opened(ran):
    window = ran[0]
    window.events.clear()
    secret = window.tmp / "run-me.exe"
    secret.write_text("x")
    window.send({"do": "open_url", "url": secret.as_uri()})
    window.send({"do": "reveal", "folder": str(secret)})
    assert window.event("failed", command="open_url") and window.event("failed", command="reveal")


def test_other_windows_and_dialogs_come_and_go(ran):
    window, alpha, _ = ran
    window.events.clear()
    window.send({"do": "window", "window": "popout-1", "title": "TGZR — Alpha", "width": 500, "height": 400})
    window.send({"do": "show", "window": "popout-1"})
    alpha.asked.clear()
    name = window.page(alpha, "popout-1")
    assert window.event("loaded", page=name)
    assert ("/", alpha.origin.removeprefix("http://")) in alpha.asked
    window.send({"do": "message", "window": "popout-1", "text": "<b>hello</b>", "seconds": 1})
    window.send({"do": "forget", "page": name})
    window.send({"do": "close", "window": "popout-1"})
    window.send({"do": "window", "window": "dialog-1", "title": "TGZR", "width": 460, "height": 200, "dialog": True})
    window.send({"do": "show", "window": "dialog-1"})
    assert window.event("panel", window="dialog-1")
    window.send({"do": "close", "window": "dialog-1"})
    window.send({"do": "hide", "window": "main"})
    assert window.event("state", window="main", visible=False)
    assert not [e for e in window.events if e["event"] == "failed"]

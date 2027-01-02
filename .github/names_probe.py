"""Two guarded local clients under names of their own, ONE shared web profile. What does each engine do?
usage: probe.py rust|qt|chromium|firefox  (TGZR_DESKTOP_WINDOW for rust)"""
import asyncio, json, os, socket, sys, tempfile, threading, time
from pathlib import Path
import uvicorn
from starlette.applications import Starlette
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route, WebSocketRoute
from tgzr.libs.localserver.guard import LaunchTokens, LocalAccessGuard

PAGE = """<!doctype html><title>%(me)s</title><body>%(me)s<script>
(async () => {
  const r = {host: location.host, step: new URLSearchParams(location.search).get('step')};
  r.seen = document.cookie; r.stored = localStorage.getItem('who');
  document.cookie = 'who=%(me)s; max-age=99999; samesite=strict';
  document.cookie = 'tossed=%(me)s; domain=localhost; max-age=99999';
  localStorage.setItem('who', '%(me)s');
  r.after = document.cookie;
  r.secure = isSecureContext; r.clipboard = !!navigator.clipboard;
  const ws = (host, path) => new Promise(ok => { const w = new WebSocket('ws://' + host + path);
    w.onmessage = e => ok(e.data); w.onerror = () => ok('refused'); setTimeout(() => ok('timeout'), 4000); });
  r.ws = await ws(location.host, '/ws');
  r.ws_other = await ws('%(other)s', '/ws?from=%(me)s');
  r.fetch_other = await fetch('http://%(other)s/?from=%(me)s', {credentials: 'include', mode: 'no-cors'}).then(x => x.type, e => 'error');
  await fetch('/report', {method: 'POST', body: JSON.stringify(r)});
})();</script>"""
reports, seen = [], []
RELINK = "relink" in sys.argv  # a new launch link each time the page changes org

class Client:
    def __init__(self, me, name):
        self.me = me
        self.sock = socket.socket(); self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]; self.host = f"{name}:{self.port}"
    def start(self, other):
        async def home(_): return HTMLResponse(PAGE % {"me": self.me, "other": other.host})
        async def report(q): reports.append(json.loads(await q.body())); return JSONResponse({})
        async def ws(w): await w.accept(); await w.send_text("hello"); await w.close()
        self.tokens = LaunchTokens()
        guard = LocalAccessGuard(Starlette(routes=[Route("/", home), Route("/report", report, methods=["POST"]), WebSocketRoute("/ws", ws)]),
            allowed_hosts={self.host}, launch_tokens=self.tokens,
            cookie_name=f"tgzr_client_{self.port}" if self.host[0] == "1" else "tgzr_client")  # by name: the same on purpose
        async def log(scope, receive, send):
            if scope["type"] in ("http", "websocket"):
                h = {k.decode(): v.decode() for k, v in scope["headers"]}
                seen.append((self.me, scope["type"], scope.get("query_string", b"").decode(), h.get("cookie", "")))
            await guard(scope, receive, send)
        self.server = uvicorn.Server(uvicorn.Config(log, log_level="error", lifespan="off"))
        threading.Thread(target=self.server.run, kwargs={"sockets": [self.sock]}, daemon=True).start()
    def url(self, step, launch=False):
        return f"http://{self.host}/?step={step}" + (f"&launch={self.tokens.issue()}" if launch else "")

def wait(test, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if (x := test()): return x
        time.sleep(0.05)
    return None

def rust(profile):
    from tgzr.edge.desktop_rust.program import Program
    events = []
    p = Program(Path(os.environ["TGZR_DESKTOP_WINDOW"]), events.append, downloads=profile.parent / "d")
    started = wait(lambda: next((e for e in events if e["event"] in ("started", "no_web_engine", "ended")), None), 40)
    p.send({"do": "window", "window": "main", "title": "names", "width": 900, "height": 600}); p.send({"do": "show", "window": "main"})
    def go(view, url):
        p.send({"do": "page", "page": f"page-{view}", "window": "main", "url": url, "origin": url.split("/?")[0], "profile": str(profile)})
        p.send({"do": "layout", "window": "main", "panel": "rail", "page": f"page-{view}"})
    return str(started), go, lambda: (p.close(), [e for e in events if e["event"] == "failed"])[1]

def qt(profile):
    from PySide6.QtCore import QObject, QUrl, Signal, qVersion
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, qWebEngineChromiumVersion
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    prof = QWebEngineProfile("names"); prof.setPersistentStoragePath(str(profile)); prof.setCachePath(str(profile / "c"))
    prof.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
    pages = {}
    class Go(QObject): sig = Signal(str, str)
    g = Go(); g.sig.connect(lambda v, u: pages.setdefault(v, QWebEnginePage(prof)).load(QUrl(u)))
    app.g = g
    return f"Qt {qVersion()} Chromium {qWebEngineChromiumVersion()}", g.sig.emit, lambda: app.quit()

def browser(kind):
    def make(profile):
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        ctx = getattr(pw, kind).launch_persistent_context(str(profile), headless=True)
        pages = {}
        def go(v, u): pages.setdefault(v, ctx.new_page()) if v not in pages else None; pages[v].goto(u); pages[v].wait_for_timeout(1500)
        return kind, go, lambda: (ctx.close(), pw.stop())
    return make

def run(kind, names, out):
    reports.clear(); seen.clear()
    a, b = Client("A", names[0]), Client("B", names[1]); a.start(b); b.start(a); time.sleep(0.5)
    profile = Path(tempfile.mkdtemp()) / "shared"; profile.mkdir()
    engine, go, end = {"rust": rust, "qt": qt}.get(kind, browser(kind))(profile)
    steps = []
    for n, (view, c, launch) in enumerate([("one", a, True), ("two", b, True), ("one", a, False), ("one", b, RELINK), ("one", a, RELINK)]):
        go(view, c.url(n, launch))
        got = wait(lambda: next((r for r in reports if r["step"] == str(n)), None), 12)
        steps.append((c.me, got)); 
    print("engine", engine)
    for me, got in steps: print(" ", me, got)
    sa, sb = ("tgzr_client=" ,) * 2
    print("  cross-site requests that carried a cookie:", sorted({(m, t, q.split("&")[0], c[:60]) for m, t, q, c in seen if "from=" in q and c}))
    print("  a client received the other's readable cookie:", sorted({(m, c[:90]) for m, t, q, c in seen if f"who={'B' if m == 'A' else 'A'}" in c})[:2])
    print("  'tossed' cookie arrived at:", sorted({(m, x) for m, *_ , c in seen for x in c.split("; ") if x.startswith("tossed")}))
    print("  requests:", [(m, t[:4], q[:14], "cookie" if "tgzr_client" in c else "-") for m, t, q, c in seen])
    print("  end", end())
    out.append(all(g for _, g in steps))

def main():
    kind, which = sys.argv[1], sys.argv[2]
    names = ("127.0.0.1", "127.0.0.1") if which == "control" else ("andarta.localhost", "miyu.localhost")
    for n in names:
        try: print("system resolves", n, sorted({x[4][0] for x in socket.getaddrinfo(n, 80)}))
        except OSError as e: print("system does not resolve", n, e)
    out = []
    if kind == "qt":
        from PySide6.QtWidgets import QApplication
        app = QApplication([])
        import PySide6.QtCore as C
        real = time.sleep
        def pump(s):
            end = time.monotonic() + s
            while time.monotonic() < end: app.processEvents(); real(0.005)
        time.sleep = pump
    run(kind, names, out)
    sys.stdout.flush(); os._exit(0 if all(out) else 1)
main()

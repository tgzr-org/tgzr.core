"""Pages that stop reconnecting once their server has stopped (D66).

NiceGUI's page reconnects forever when its server goes away. A browser tab
left open on a stopped local server then keeps failing to connect, every few
seconds, for as long as it stays open; a browser profile with many such tabs
was seen delaying every new WebSocket to ``127.0.0.1``.

* :func:`stop_notice_head`: a script for ``ui.add_head_html(..., shared=True)``.
  It defines ``window.tgzrStopped(message, retry)``, which stops the page's
  reconnection, disconnects it and shows ``message`` over the page. With
  ``give_up_after``, a page that has been unable to reconnect for that many
  seconds (a crashed or killed server) does the same, with a "Try again"
  button.
* :class:`NoticeServer`: a ``uvicorn.Server`` that tells every connected page
  (:func:`notify_stopped`) before it closes their connections, whatever stops
  it (Ctrl+C, SIGTERM, ``should_exit``).

A server that is about to come back on the same port (a ``--reload`` child)
uses ``stop_message=None`` and ``give_up_after=None``: its pages keep
reconnecting.
"""

from __future__ import annotations

import asyncio
import json
import logging
import socket
from typing import Any

import uvicorn

log = logging.getLogger("tgzr.libs.localserver.stop_notice")

NOTIFY_TIMEOUT = 1.0  # seconds: a stuck page never holds the shutdown longer
FLUSH_DELAY = 0.2  # seconds: let the notices leave before uvicorn closes the sockets

_SCRIPT = """<script>
(() => {
  const giveUpAfter = %(give_up_after)s;  // seconds, or null: reconnect forever
  const lostMessage = %(lost_message)s;
  let stopped = false;
  window.tgzrStopped = (message, retry) => {
    if (stopped) return;
    stopped = true;
    if (window.socket) {
      window.socket.io.reconnection(false);
      window.socket.disconnect();
    }
    const popup = document.getElementById("popup");
    if (popup) popup.style.display = "none";
    const overlay = document.createElement("div");
    overlay.id = "tgzr-stopped";
    overlay.setAttribute("role", "alertdialog");
    overlay.style.cssText = "position:fixed;inset:0;z-index:100000;display:flex;flex-direction:column;" +
      "align-items:center;justify-content:center;gap:1em;padding:16px;text-align:center;" +
      "background:rgba(20,20,20,0.85);color:#fff;font:16px/1.5 sans-serif";
    const text = document.createElement("div");
    text.textContent = message;
    overlay.appendChild(text);
    if (retry) {
      const button = document.createElement("button");
      button.textContent = "Try again";
      button.style.cssText = "padding:0.4em 1.2em;font:inherit;cursor:pointer";
      button.onclick = () => location.reload();
      overlay.appendChild(button);
    }
    document.body.appendChild(overlay);
  };
  if (giveUpAfter === null) return;
  const hook = setInterval(() => {
    if (!window.socket) return;  // created when the page mounts
    clearInterval(hook);
    let lostSince = null;
    window.socket.on("connect", () => { lostSince = null; });
    window.socket.on("disconnect", () => { lostSince = Date.now(); });
    window.socket.io.on("reconnect_attempt", () => {
      if (lostSince === null) lostSince = Date.now();
      if (Date.now() - lostSince > giveUpAfter * 1000) window.tgzrStopped(lostMessage, true);
    });
  }, 100);
})();
</script>"""


def stop_notice_head(
    *, give_up_after: float | None, lost_message: str = "Lost the connection to this page's server."
) -> str:
    """The page script (see the module). ``give_up_after``: seconds without a
    connection before the page stops trying (``None``: never)."""
    if give_up_after is not None and give_up_after <= 0:
        raise ValueError(f"give_up_after must be positive or None, not {give_up_after!r}")
    return _SCRIPT % {
        "give_up_after": "null" if give_up_after is None else json.dumps(float(give_up_after)),
        "lost_message": _js_string(lost_message),
    }


def _js_string(text: str) -> str:
    # Escape "<" so the text can never close the <script> element.
    return json.dumps(text).replace("<", "\\u003c")


async def notify_stopped(message: str) -> int:
    """Tell every connected page that its server stopped; returns how many
    were told. Failures are logged, never raised: this runs during a shutdown."""
    from nicegui import Client, core

    code = f"window.tgzrStopped && window.tgzrStopped({_js_string(message)}, false)"
    clients = [c for c in list(Client.instances.values()) if c.has_socket_connection]
    if not clients:
        return 0

    async def emit(client: Any) -> None:
        # Sent directly, not through the client's outbox: the outbox may not run
        # again before the connections close. A message without "_id" is accepted.
        await core.sio.emit("run_javascript", {"code": code}, room=client.id)

    try:
        results = await asyncio.wait_for(
            asyncio.gather(*(emit(c) for c in clients), return_exceptions=True), timeout=NOTIFY_TIMEOUT
        )
    except TimeoutError:
        log.warning("telling the open pages that the server stopped took too long")
        return 0
    failed = [r for r in results if isinstance(r, BaseException)]
    for error in failed:
        log.warning("could not tell a page that the server stopped: %s", error)
    await asyncio.sleep(FLUSH_DELAY)
    return len(clients) - len(failed)


class NoticeServer(uvicorn.Server):
    """A ``uvicorn.Server`` that runs :func:`notify_stopped` with
    ``stop_message`` before closing the connections (``None``: it does not)."""

    def __init__(self, config: uvicorn.Config, *, stop_message: str | None) -> None:
        super().__init__(config)
        self.stop_message = stop_message

    async def shutdown(self, sockets: list[socket.socket] | None = None) -> None:
        if self.stop_message is not None:
            try:
                await notify_stopped(self.stop_message)
            except Exception:  # noqa: BLE001 - never block the shutdown
                log.exception("could not tell the open pages that the server stopped")
        await super().shutdown(sockets)

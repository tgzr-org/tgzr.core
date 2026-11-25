"""The first-run splash: the TGZR logo on #121212, a spinner and uv's current step.

Its own process (``python -m tgzr.edge.bootstrap.splash <version> <log>``), so it keeps
spinning while the desktop starts in the launcher's process. It writes ``ready`` on stdout
once shown, then follows stdin, one message a line: ``line <text>`` (the current step),
``start`` (installed: the desktop is starting), ``fail <text>`` (the failure view, until
Close). The end of stdin closes it, unless it shows a failure; :data:`START_LIMIT` seconds after
``start`` it closes anyway.

Texts stay in Latin-1, with "..." for an ellipsis: on Linux the standalone Python's Tk
draws with core X fonts (no Xft), which have no glyph for characters like U+2026 and show
garbage instead.

Tk only (the standalone Python that PyApp installs comes with it): Qt is what is
being installed. Building :class:`Splash` raises when there is no display.
"""

from __future__ import annotations

import os
import queue
import sys
import threading
from collections.abc import Iterable
from pathlib import Path

__all__ = ["BACKGROUND", "START_LIMIT", "Splash", "main"]

LOGO = Path(__file__).with_name("logo.png")  # tgzr.libs.nice's logo_only_square_black.png
BACKGROUND = "#121212"
TEXT = "#c8c8c8"
DIM = "#8a8a8a"
BAR = "#6e6e6e"
TRACK = "#1f1f1f"
WIDTH = 380  # pixels: the text column under the logo
START_LIMIT = 60  # seconds the splash waits for the desktop's window after "start"


class Splash:
    def __init__(self, version: str, log: Path) -> None:
        import tkinter as tk
        from tkinter import font, ttk

        self.log = log
        self.version = version
        self.root = root = tk.Tk()
        root.withdraw()
        root.title("TGZR")
        root.configure(bg=BACKGROUND)
        root.overrideredirect(True)  # no window frame: the dark card only
        self._icon = tk.PhotoImage(master=root, file=str(LOGO))
        self._logo = self._icon.subsample(2)
        root.iconphoto(True, self._icon)
        base = font.nametofont("TkDefaultFont", root)
        self._title_font = base.copy()
        self._title_font.configure(size=13)
        self._small_font = base.copy()
        self._small_font.configure(size=9)

        style = ttk.Style(root)
        style.theme_use("clam")  # the theme whose progress bar takes colors
        style.configure(
            "TGZR.Horizontal.TProgressbar",
            troughcolor=TRACK,
            background=BAR,
            bordercolor=BACKGROUND,
            lightcolor=BAR,
            darkcolor=BAR,
        )
        frame = tk.Frame(root, bg=BACKGROUND, padx=36, pady=28)
        frame.pack()
        tk.Label(frame, image=self._logo, bg=BACKGROUND, width=WIDTH).pack(pady=(0, 18))
        self.title = tk.Label(frame, text=f"Installing TGZR {version}", fg=TEXT, bg=BACKGROUND, font=self._title_font)
        self.title.pack()
        self.subtitle = tk.Label(
            frame, text="First start: this can take a few minutes", fg=DIM, bg=BACKGROUND, wraplength=WIDTH
        )
        self.subtitle.pack(pady=(4, 14))
        self.bar = ttk.Progressbar(frame, mode="indeterminate", length=WIDTH - 60, style="TGZR.Horizontal.TProgressbar")
        self.bar.pack()
        self.line = tk.Label(frame, text="", fg=DIM, bg=BACKGROUND, font=self._small_font)
        self.line.pack(pady=(10, 0))
        self.close = tk.Button(
            frame,
            text="Close",
            command=root.destroy,
            bg="#2a2a2a",
            fg=TEXT,
            activebackground="#3a3a3a",
            activeforeground=TEXT,
            relief="flat",
            padx=14,
        )
        root.bind("<Escape>", lambda _e: root.destroy() if self.failed else None)
        self.failed = False

        self._center()
        root.deiconify()
        root.lift()

    def _center(self) -> None:
        """Fit the window to its content, centered on the screen."""
        root = self.root
        root.update_idletasks()
        w, h = root.winfo_reqwidth(), root.winfo_reqheight()
        root.geometry(f"{w}x{h}+{(root.winfo_screenwidth() - w) // 2}+{(root.winfo_screenheight() - h) // 2}")

    def show_line(self, line: str) -> None:
        """One line, cut with "..." to the text column (the window never changes size meanwhile)."""
        line = line.encode("latin-1", "replace").decode("latin-1")  # see the module docstring
        fit = self._small_font.measure
        if fit(line) > WIDTH:
            while line and fit(line + "...") > WIDTH:
                line = line[:-1]
            line += "..."
        self.line.configure(text=line)

    def show_failure(self, last: str) -> None:
        self.failed = True
        self.bar.stop()
        self.bar.pack_forget()
        self.title.configure(text="The TGZR install failed")
        self.subtitle.configure(text=f"See {self.log}")
        self.line.configure(text=last or "uv gave no message", wraplength=WIDTH)
        self.close.pack(pady=(16, 0))
        self._center()  # the error and the Close button make it taller
        self.root.focus_force()

    def show_start(self) -> None:
        self.title.configure(text=f"Starting TGZR {self.version}")
        self.subtitle.configure(text="Opening the desktop")
        self.line.configure(text="")
        self.root.after(START_LIMIT * 1000, lambda: None if self.failed else self.root.destroy())

    def follow(self, messages: Iterable[str]) -> int:
        """Show ``messages`` (the launcher's, see the module docstring) until they end."""
        inbox: queue.Queue[str | None] = queue.Queue()

        def read() -> None:
            for message in messages:
                inbox.put(message.rstrip("\r\n"))
            inbox.put(None)  # the launcher closed its end (or died)

        threading.Thread(target=read, daemon=True).start()
        self.bar.start(12)

        def poll() -> None:
            while True:
                try:
                    message = inbox.get_nowait()
                except queue.Empty:
                    break
                if message is None:
                    if not self.failed:
                        self.root.destroy()
                    return
                kind, _, text = message.partition(" ")
                if kind == "line":
                    self.show_line(text)
                elif kind == "start":
                    self.show_start()
                elif kind == "fail":
                    self.show_failure(text)
            self.root.after(100, poll)

        self.root.after(100, poll)
        self.root.mainloop()
        return 0


def main(argv: list[str] | None = None) -> int:
    version, log = (sys.argv[1:] if argv is None else argv)[:2]
    try:
        splash = Splash(version, Path(log))
    except Exception:  # noqa: BLE001 - no Tk or no display: the launcher uses the console
        return 1
    os.write(1, b"ready\n")  # fd 1, not sys.stdout (None under pythonw)
    with open(0, encoding="utf-8", errors="replace", closefd=False) as messages:
        return splash.follow(messages)


if __name__ == "__main__":
    sys.exit(main())

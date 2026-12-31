# tgzr.edge.desktop_rust

The TGZR desktop with a small Rust window on the web engine the system already has: the
`tgzr-rust` command. [`tgzr.edge.desktop_qt`](../tgzr.edge.desktop_qt) is the same desktop with a
Qt window. Both are supported; they use the same home, one at a time.

| | `tgzr.edge.desktop_rust` | `tgzr.edge.desktop_qt` |
| --- | --- | --- |
| Web engine | the system's: WebView2 (Windows), WebKitGTK 4.1 (Linux) | Qt WebEngine, installed with it |
| Window's download | about 3 MB | about 200 MB |
| Windows | 10 and 11 | 10 and 11 |
| Linux | Ubuntu 22.04, Debian 12, Fedora, Rocky and RHEL 10, or newer | also older ones, such as Rocky and RHEL 8 and 9 |

On Windows 11 WebView2 is there. On Linux the window may need `sudo apt install libwebkit2gtk-4.1-0`
(Fedora: `sudo dnf install webkit2gtk4.1`): TGZR says so when it is missing.

## How it works

- Every decision (which org is open, what Manage shows, when TGZR quits) is taken in Python, in
  [`tgzr.edge.desktop_common`](../tgzr.edge.desktop_common) (`desktop.py`, `manage.py`, `closing.py`).
- `window.py` sends the result to the window's program, one JSON command per line on its standard
  input, and gets its events, one JSON line each, from its standard output (`program.py`).
- `rust/` is that program. It shows what it is told, and ends when its input ends. It never gets the
  agent's address nor its secret.

An org's page is kept apart, and `tests/test_window_program.py` checks it on the real program:

1. each org has a profile folder of its own (`<home>/desktop/profiles_rust/<org>`): no cookie of
   another org;
2. it can call nothing of the program: only TGZR's own pages, shipped in the program, can;
3. it stays at its client's address, frames included; other addresses go to the browser;
4. it gets the clipboard, and no other permission (camera, position...).

On Linux with WebKitGTK older than 2.52 (Ubuntu 22.04 has 2.50), a page cannot go full screen: that
version stops the whole program when one does.

A file that a page downloads goes to `<home>/desktop/downloads` first, then TGZR asks where to save it.

## Development

A development install has no program: build it, and say where it is. This needs
[Rust](https://rustup.rs) and, on Linux, `libwebkit2gtk-4.1-dev`.

```bash
cd packages/tgzr.edge.desktop_rust/rust && cargo build --release
export TGZR_DESKTOP_WINDOW=$PWD/target/release/tgzr-desktop-window   # .exe on Windows
uv run tgzr-rust
```

The tests on the real program need that variable and a screen. Those that click and type need
`TGZR_TEST_INPUT=1` too: they use the mouse, the keyboard and the clipboard of the whole screen, so
set it only on a virtual screen:

```bash
TGZR_TEST_INPUT=1 xvfb-run -s "-screen 0 1500x1000x24" uv run pytest packages/tgzr.edge.desktop_rust
```

`.github/workflows/desktop-window.yml` builds and tests the program on Windows and Linux, and keeps
it. `tools/release.py build --window-programs FOLDER` puts it in the wheels, one per system.

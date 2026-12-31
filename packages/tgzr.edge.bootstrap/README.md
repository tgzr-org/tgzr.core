# tgzr.edge.bootstrap

The launcher of the one-file `tgzr` executables (`packaging/pyapp/build.py`). There is one per window:
`tgzr-qt-…` (`tgzr.edge.desktop_qt`) and `tgzr-rust-…` (`tgzr.edge.desktop_rust`).

PyApp installs only this small package, with Python embedded in the executable. Then the launcher:

- **when its window's package is installed at its own version** (every start but the first), runs
  the desktop at once, in the same process: `tgzr` behaves exactly as `python -m <package>`;
- **otherwise** installs `<package>==<its version>` into the executable's environment with
  uv, behind a splash (the TGZR logo, a spinner and uv's current step), then starts the desktop.
  The splash runs in its own process and stays until the desktop's window is shown.

Commands (`tgzr signin …`, `tgzr --headless`, `tgzr --help`…) and `TGZR_NO_SPLASH=1` show the
install's progress on the console instead of the splash. A failed install shows uv's error and
the log `<environment>/tgzr-install.log`. Two first starts at once install once: the second
waits for the first.

## `tgzr self update`

The launcher installs the newest TGZR in the executable's environment, with the same window, then
says which version it is (`update.py`). It refuses while a TGZR of that environment runs. PyApp's own
`self update` is off: it installs the version baked in the executable again. Executables built until
0.401.6 still have it: download a new one once.

## The index

The package index is the one baked in by `build.py` (`--index-url`, `--find-links`), else
`TGZR_INDEX_URL`, else the tgzr beta index. Standard library only, besides uv.

See `desktop.md` ("Command line") in the V3 design.

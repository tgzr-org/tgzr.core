"""The bootstrap the agent hands to a DCC (dcc.md "Inside the DCC").

Pure Python, standard library only: it is **copied next to the environment**
(``<env>/tgzr_bootstrap.py``), not installed in it, and run by the DCC's own
interpreter after startup (Blender: ``--python``). It:

1. puts the package folder (``TGZR_DCC_SITE``, else ``site/`` next to this
   file) at the **front** of ``sys.path``;
2. checks that the interpreter matches the lock header (Python version and
   platform), and stops with a message otherwise;
3. hands over to ``tgzr.dcc.core.runtime.start(<dcc name>)``, which imports the
   DCC integration (``tgzr.dcc.<name>``), builds the ``DccContext`` and loads
   the plugins.
"""

from __future__ import annotations

import os
import platform
import site as _site
import sys
from pathlib import Path

__all__ = ["BootstrapError", "check_lock_header", "interpreter_target", "main", "prepare_path"]


class BootstrapError(RuntimeError):
    pass


def interpreter_target() -> tuple[str, str]:
    """``("3.13", "x86_64-pc-windows-msvc")`` for this interpreter (uv's triple)."""
    machine = platform.machine().lower()
    arch = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "aarch64", "aarch64": "aarch64"}.get(machine, machine)
    if sys.platform == "win32":
        plat = arch + "-pc-windows-msvc"
    elif sys.platform == "darwin":
        plat = arch + "-apple-darwin"
    else:
        plat = arch + "-unknown-linux-gnu"
    return ".".join(map(str, sys.version_info[:2])), plat


def _platform_matches(locked: str, actual: str) -> bool:
    # A lock for "x86_64-manylinux_2_28" fits a "x86_64-unknown-linux-gnu" interpreter.
    if locked == actual:
        return True
    la, _, lrest = locked.partition("-")
    aa, _, arest = actual.partition("-")
    if la != aa:
        return False
    return ("linux" in lrest and "linux" in arest) or ("darwin" in lrest and "darwin" in arest)


def check_lock_header(lock_text: str, *, target: tuple[str, str] | None = None) -> None:
    """Raise :class:`BootstrapError` when the lock was resolved for another interpreter."""
    version, plat = target or interpreter_target()
    for line in lock_text.splitlines():
        if line.startswith("# target:"):
            parts = line[len("# target:") :].split()
            if len(parts) < 2:
                return
            want_version, want_plat = parts[0], parts[1]
            want_minor = ".".join(want_version.split(".")[:2])
            if want_minor != version or not _platform_matches(want_plat, plat):
                raise BootstrapError(
                    f"This environment was built for Python {want_minor} on {want_plat}, "
                    f"but this program runs Python {version} on {plat}. "
                    "Start it again from TGZR so the right environment is used."
                )
            return
        if line and not line.startswith("#"):
            return  # past the header


def prepare_path(site: Path) -> None:
    """``site`` at the front of ``sys.path`` (its ``.pth`` files processed)."""
    entry = str(site)
    if entry in sys.path:
        sys.path.remove(entry)
    before = list(sys.path)
    _site.addsitedir(entry)  # appends the folder and what its .pth files add
    added = [p for p in sys.path if p not in before]
    for p in added:
        sys.path.remove(p)
    sys.path[0:0] = [entry, *[p for p in added if p != entry]]
    # namespace packages already imported (``tgzr`` from the DCC's own path) must see the new portion
    for name in ("tgzr", "tgzr.dcc"):
        mod = sys.modules.get(name)
        path = getattr(mod, "__path__", None)
        if path is not None:
            portion = str(site.joinpath(*name.split(".")))
            if os.path.isdir(portion) and portion not in list(path):
                try:
                    path.insert(0, portion)  # type: ignore[union-attr]
                except AttributeError:
                    path.append(portion)  # type: ignore[union-attr]


def main(site: str | os.PathLike[str] | None = None, dcc: str | None = None) -> object:
    """Run the bootstrap; returns the runtime (``tgzr.dcc.core.runtime.DccRuntime``)."""
    if os.environ.get("TGZR_DCC_BOOTSTRAPPED") == "1" and "tgzr.dcc.core.runtime" in sys.modules:
        return sys.modules["tgzr.dcc.core.runtime"].current()  # type: ignore[attr-defined]
    folder = Path(site or os.environ.get("TGZR_DCC_SITE") or Path(__file__).resolve().with_name("site"))
    if not folder.is_dir():
        raise BootstrapError(f"The TGZR package folder {folder} does not exist. Start this program from TGZR.")
    lock = folder.parent / "lock.txt"
    if lock.is_file():
        check_lock_header(lock.read_text(encoding="utf-8"))
    prepare_path(folder)
    name = dcc or os.environ.get("TGZR_DCC_NAME") or ""
    if not name:
        raise BootstrapError("TGZR_DCC_NAME is not set: the bootstrap does not know which DCC runs it.")
    os.environ["TGZR_DCC_BOOTSTRAPPED"] = "1"
    from tgzr.dcc.core import runtime

    return runtime.start(name)


if __name__ == "__main__":
    try:
        main()
    except BootstrapError as _e:
        sys.stderr.write(f"TGZR: {_e}\n")
        raise

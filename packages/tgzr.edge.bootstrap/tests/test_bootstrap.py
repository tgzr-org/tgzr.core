"""The launcher: fast path, install path (with a fake uv), console or splash, the install lock."""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

import pytest
from tgzr.edge.bootstrap import launcher

REPO = Path(__file__).resolve().parents[3]


@pytest.fixture
def desktop(monkeypatch):
    """The installed desktop version, and the desktop runs recorded instead of started."""
    state = {"version": None, "runs": []}
    monkeypatch.setattr(launcher, "installed", lambda dist=launcher.DESKTOP: state["version"])
    monkeypatch.setattr(launcher, "own_version", lambda: "0.308")
    monkeypatch.setattr(launcher, "run_desktop", lambda argv: state["runs"].append(list(argv)) or 0)
    monkeypatch.delenv("TGZR_NO_SPLASH", raising=False)
    monkeypatch.delenv("TGZR_INDEX_URL", raising=False)
    monkeypatch.delenv("TGZR_FIND_LINKS", raising=False)
    return state


def fake_uv(tmp_path: Path, lines: list[str], code: int = 0) -> list[str]:
    script = tmp_path / "fake_uv.py"
    script.write_text(f"import sys\nfor line in {lines!r}:\n    print(line, file=sys.stderr)\nsys.exit({code})\n")
    return [sys.executable, str(script)]


def test_the_installed_desktop_runs_at_once_without_uv(desktop, monkeypatch):
    desktop["version"] = "0.308"
    monkeypatch.setattr(launcher, "install", lambda *a, **k: pytest.fail("no install when up to date"))
    assert launcher.main(argv=["--org", "https://a.example"]) == 0
    assert desktop["runs"] == [["--org", "https://a.example"]]


def test_install_streams_uv_lines_to_progress_and_log(desktop, tmp_path):
    log = tmp_path / "tgzr-install.log"
    seen: list[str] = []
    calls: list[tuple[str, str, list[str]]] = []

    def command(version, index, links):
        calls.append((version, index, list(links)))
        return fake_uv(
            tmp_path,
            [
                "Using Python 3.12.16 environment at: /very/long/path",
                "Resolved 92 packages in 1.2s",
                "Downloading pyside6-essentials (98.6MiB)",
            ],
        )

    code = launcher.install("0.308", "https://idx/simple", ["/wheels"], seen.append, log=log, command=command)
    assert code == 0
    assert calls == [("0.308", "https://idx/simple", ["/wheels"])]
    assert seen[1:] == [
        "Resolving packages...",
        "Resolved 92 packages in 1.2s",
        "Downloading pyside6-essentials (98.6MiB)",
    ]
    assert "/very/long/path" in log.read_text()  # the log keeps uv's own words
    assert "Downloading pyside6-essentials" in log.read_text()
    assert not log.with_name(log.name + ".lock").exists()  # released


def test_a_failed_install_returns_its_code_and_never_starts_the_desktop(desktop, tmp_path, monkeypatch):
    monkeypatch.setenv("TGZR_NO_SPLASH", "1")
    monkeypatch.setattr(launcher, "log_file", lambda: tmp_path / "tgzr-install.log")
    monkeypatch.setattr(
        launcher, "install_command", lambda v, i, f: fake_uv(tmp_path, ["error: No solution found"], code=2)
    )
    assert launcher.main(argv=[]) == 2
    assert desktop["runs"] == []
    assert "No solution found" in (tmp_path / "tgzr-install.log").read_text()


def test_after_the_install_the_desktop_starts_with_the_same_arguments(desktop, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(launcher, "log_file", lambda: tmp_path / "tgzr-install.log")

    def install(version, index, links, progress):
        assert (version, index, links) == ("0.308", "https://custom/simple", ["/w1", "/w2"])
        progress("Installed 92 packages")
        desktop["version"] = "0.308"
        return 0

    monkeypatch.setattr(launcher, "install", install)
    monkeypatch.setenv("TGZR_FIND_LINKS", "/w2")
    assert launcher.main("https://custom/simple", ["/w1"], argv=["signin", "--org", "https://a.example"]) == 0
    assert desktop["runs"] == [["signin", "--org", "https://a.example"]]
    assert "tgzr: Installed 92 packages" in capsys.readouterr().err  # a command: console, not splash


def test_the_index_comes_from_the_build_else_the_environment_else_the_default(desktop, monkeypatch, tmp_path):
    used: list[str] = []
    monkeypatch.setattr(launcher, "log_file", lambda: tmp_path / "tgzr-install.log")
    monkeypatch.setattr(launcher, "install", lambda v, index, links, progress: used.append(index) or 1)
    monkeypatch.setenv("TGZR_NO_SPLASH", "1")
    launcher.main(argv=[])
    monkeypatch.setenv("TGZR_INDEX_URL", "https://env/simple")
    launcher.main(argv=[])
    launcher.main("https://baked/simple", argv=[])
    assert used == [launcher.DEFAULT_INDEX, "https://env/simple", "https://baked/simple"]


@pytest.mark.parametrize(
    ("argv", "console"),
    [
        ([], False),
        (["tgzr://a.example/hub"], False),
        (["--org", "https://a.example"], False),
        (["--home-dir", "/h"], False),
        (["signin", "--org", "x"], True),
        (["--home-dir", "/h", "envs", "list"], True),
        (["--home-dir=/h", "agent"], True),
        (["self", "update"], True),
        (["--headless"], True),
        (["--help"], True),
        (["--web", "--org", "x"], True),
    ],
)
def test_commands_and_headless_uses_get_the_console(argv, console):
    assert launcher.wants_console(argv, environ={}) is console


def test_tgzr_no_splash_forces_the_console():
    assert launcher.wants_console([], environ={"TGZR_NO_SPLASH": "1"}) is True


def test_a_second_launcher_waits_for_the_first_install(desktop, tmp_path):
    log = tmp_path / "tgzr-install.log"
    first = launcher.InstallLock(log.with_name(log.name + ".lock"))
    assert first.acquire()
    seen: list[str] = []

    def finish():
        time.sleep(0.3)
        desktop["version"] = "0.308"  # the first launcher installed it
        first.release()

    threading.Thread(target=finish).start()
    code = launcher.install(
        "0.308", "i", [], seen.append, log=log, command=lambda *a: pytest.fail("no second install"), poll=0.05
    )
    assert code == 0 and seen == ["Waiting for another TGZR install..."]


def test_a_stale_lock_is_taken_over(tmp_path):
    path = tmp_path / "x.lock"
    path.write_text("12345")
    old = time.time() - launcher.STALE_AFTER - 5
    os.utime(path, (old, old))
    lock = launcher.InstallLock(path)
    assert lock.acquire()
    assert path.read_text() == str(os.getpid())
    assert not launcher.InstallLock(path).acquire()  # a live one is not
    lock.release()
    assert not path.exists()


def test_the_launcher_runs_the_real_desktop_module(monkeypatch):
    """The fast path for real: tgzr.edge.desktop's __main__ in this process (--help exits 0)."""
    with pytest.raises(SystemExit) as e:
        launcher.run_desktop(["--help"])
    assert e.value.code == 0


def test_the_splash_logo_is_the_reference_logo():
    ref = REPO / "packages/tgzr.libs.nice/src/tgzr/libs/nice/static_files/tgzr_assets/tgzr/logo_only_square_black.png"
    from tgzr.edge.bootstrap import splash

    assert splash.LOGO.read_bytes() == ref.read_bytes()


def test_the_splash_shows_progress_then_closes(tmp_path):
    tk = pytest.importorskip("tkinter")
    from tgzr.edge.bootstrap.splash import BACKGROUND, Splash

    try:
        s = Splash("0.308", tmp_path / "tgzr-install.log")
    except tk.TclError:
        pytest.skip("no display")
    assert s.root.cget("bg") == BACKGROUND
    assert s.title.cget("text") == "Installing TGZR 0.308"

    s.root.update_idletasks()
    height = s.root.winfo_reqheight()
    s.show_line("Downloading " + "a-very-long-package-name-" * 8)
    s.root.update_idletasks()
    assert s.line.cget("text").endswith("...")  # cut to one line, never wrapped
    s.show_line("Resolving packages\u2026")
    assert s.line.cget("text") == "Resolving packages?"  # no glyph in core X fonts
    assert s.root.winfo_reqheight() == height

    def work(progress):
        progress("Resolved 92 packages in 1.2s")
        time.sleep(0.3)
        return 0

    assert s.run(work) == 0


def test_the_splash_shows_a_failure_until_closed(tmp_path):
    tk = pytest.importorskip("tkinter")
    from tgzr.edge.bootstrap.splash import Splash

    try:
        s = Splash("0.308", tmp_path / "tgzr-install.log")
    except tk.TclError:
        pytest.skip("no display")
    original = s.show_failure

    def failed(last):
        original(last)
        assert s.title.cget("text") == "The TGZR install failed"
        assert "No solution found" in s.line.cget("text")
        assert str(tmp_path) in s.subtitle.cget("text")
        s.root.after(50, s.close.invoke)

    s.show_failure = failed  # type: ignore[method-assign]
    assert s.run(lambda progress: progress("error: No solution found") or 2) == 2

"""The launcher: fast path, install path (with a fake uv), console or splash, the install lock."""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

import pytest
from tgzr.edge.bootstrap import launcher, update

QT = launcher.DESKTOPS["qt"]
REPO = Path(__file__).resolve().parents[3]


@pytest.fixture
def desktop(monkeypatch):
    """The installed desktop version, and the desktop runs recorded instead of started."""
    state = {"version": None, "runs": []}
    monkeypatch.setattr(launcher, "installed", lambda dist: state["version"])
    monkeypatch.setattr(launcher, "own_version", lambda: "0.308")
    monkeypatch.setattr(launcher, "run_desktop", lambda _desktop, argv: state["runs"].append(list(argv)) or 0)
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
    assert launcher.main("qt", argv=["--org", "https://a.example"]) == 0
    assert desktop["runs"] == [["--org", "https://a.example"]]


def test_each_executable_starts_its_own_window(desktop, monkeypatch):
    desktop["version"] = "0.308"
    started: list[str] = []
    monkeypatch.setattr(launcher, "run_desktop", lambda package, argv: started.append(package) or 0)
    assert launcher.main("qt", argv=[]) == 0 and launcher.main("rust", argv=[]) == 0
    assert started == ["tgzr.edge.desktop_qt", "tgzr.edge.desktop_rust"]
    with pytest.raises(KeyError):
        launcher.main("other", argv=[])


def test_install_streams_uv_lines_to_progress_and_log(desktop, tmp_path):
    log = tmp_path / "tgzr-install.log"
    seen: list[str] = []
    calls: list[tuple[str, str, list[str]]] = []

    def command(_desktop, version, index, links):
        calls.append((version, index, list(links)))
        return fake_uv(
            tmp_path,
            [
                "Using Python 3.12.16 environment at: /very/long/path",
                "Resolved 92 packages in 1.2s",
                "Downloading pyside6-essentials (98.6MiB)",
            ],
        )

    code = launcher.install(QT, "0.308", "https://idx/simple", ["/wheels"], seen.append, log=log, command=command)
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
        launcher, "install_command", lambda d, v, i, f: fake_uv(tmp_path, ["error: No solution found"], code=2)
    )
    assert launcher.main("qt", argv=[]) == 2
    assert desktop["runs"] == []
    assert "No solution found" in (tmp_path / "tgzr-install.log").read_text()


def test_after_the_install_the_desktop_starts_with_the_same_arguments(desktop, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(launcher, "log_file", lambda: tmp_path / "tgzr-install.log")

    def install(_desktop, version, index, links, progress):
        assert (version, index, links) == ("0.308", "https://custom/simple", ["/w1", "/w2"])
        progress("Installed 92 packages")
        desktop["version"] = "0.308"
        return 0

    monkeypatch.setattr(launcher, "install", install)
    monkeypatch.setenv("TGZR_FIND_LINKS", "/w2")
    assert launcher.main("qt", "https://custom/simple", ["/w1"], argv=["signin", "--org", "https://a.example"]) == 0
    assert desktop["runs"] == [["signin", "--org", "https://a.example"]]
    assert "tgzr: Installed 92 packages" in capsys.readouterr().err  # a command: console, not splash


def test_the_index_comes_from_the_build_else_the_environment_else_the_default(desktop, monkeypatch, tmp_path):
    used: list[str] = []
    monkeypatch.setattr(launcher, "log_file", lambda: tmp_path / "tgzr-install.log")
    monkeypatch.setattr(launcher, "install", lambda d, v, index, links, progress: used.append(index) or 1)
    monkeypatch.setenv("TGZR_NO_SPLASH", "1")
    launcher.main("qt", argv=[])
    monkeypatch.setenv("TGZR_INDEX_URL", "https://env/simple")
    launcher.main("qt", argv=[])
    launcher.main("qt", "https://baked/simple", argv=[])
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
        QT, "0.308", "i", [], seen.append, log=log, command=lambda *a: pytest.fail("no second install"), poll=0.05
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
    """The fast path for real: the Qt desktop's __main__ in this process (--help exits 0)."""
    with pytest.raises(SystemExit) as e:
        launcher.run_desktop(QT, ["--help"])
    assert e.value.code == 0


def test_the_splash_logo_is_the_reference_logo():
    ref = REPO / "packages/tgzr.libs.nice/src/tgzr/libs/nice/static_files/tgzr_assets/tgzr/logo_only_square_black.png"
    from tgzr.edge.bootstrap import splash

    assert splash.LOGO.read_bytes() == ref.read_bytes()


def test_the_splash_follows_the_launcher_then_closes_at_the_end_of_its_input(tmp_path):
    tk = pytest.importorskip("tkinter")
    from tgzr.edge.bootstrap.splash import BACKGROUND, Splash

    try:
        s = Splash("0.309", tmp_path / "tgzr-install.log")
    except tk.TclError:
        pytest.skip("no display")
    assert s.root.cget("bg") == BACKGROUND
    assert s.title.cget("text") == "Installing TGZR 0.309"

    s.root.update_idletasks()
    height = s.root.winfo_reqheight()
    s.show_line("Downloading " + "a-very-long-package-name-" * 8)
    s.root.update_idletasks()
    assert s.line.cget("text").endswith("...")  # cut to one line, never wrapped
    s.show_line("Resolving packages\u2026")
    assert s.line.cget("text") == "Resolving packages?"  # no glyph in core X fonts
    assert s.root.winfo_reqheight() == height

    titles: list[str] = []
    s.root.after(400, lambda: titles.append(s.title.cget("text")))
    assert s.follow(["line Resolved 92 packages in 1.2s\n", "start\n"]) == 0  # then the input ends
    assert titles == [] or titles == ["Starting TGZR 0.309"]


def test_the_splash_shows_a_failure_until_closed(tmp_path):
    tk = pytest.importorskip("tkinter")
    from tgzr.edge.bootstrap.splash import Splash

    try:
        s = Splash("0.309", tmp_path / "tgzr-install.log")
    except tk.TclError:
        pytest.skip("no display")
    original = s.show_failure

    def failed(last):
        original(last)
        assert s.title.cget("text") == "The TGZR install failed"
        assert "No solution found" in s.line.cget("text")
        assert str(tmp_path) in s.subtitle.cget("text")
        s.root.after(300, s.close.invoke)  # still open after the input ended

    s.show_failure = failed  # type: ignore[method-assign]
    assert s.follow(["line Resolving packages...\n", "fail error: No solution found\n"]) == 0


# -- the splash process, seen from the launcher (a fake splash: no Tk needed) ------------


def fake_splash(tmp_path: Path, ready: bool = True) -> list[str]:
    """A splash that records its input in splash.txt (and "EOF" when it ends)."""
    script = tmp_path / "fake_splash.py"
    record = tmp_path / "splash.txt"
    script.write_text(
        "import os, sys\n"
        + ("os.write(1, b'ready\\n')\n" if ready else "sys.exit(1)\n")
        + f"with open({str(record)!r}, 'w') as out:\n"
        + "    for line in sys.stdin:\n"
        + "        out.write(line); out.flush()\n"
        + "    out.write('EOF\\n')\n"
    )
    return [sys.executable, str(script)]


@pytest.fixture
def splash(desktop, tmp_path, monkeypatch):
    """main() takes the splash path, with a fake splash process; returns its record."""
    real = launcher.SplashProcess.start.__func__  # type: ignore[attr-defined]
    cmd = fake_splash(tmp_path)
    monkeypatch.setattr(
        launcher.SplashProcess, "start", classmethod(lambda cls, v, log, command=None: real(cls, v, log, cmd))
    )
    monkeypatch.setattr(launcher, "log_file", lambda: tmp_path / "tgzr-install.log")
    return tmp_path / "splash.txt"


def _record(path: Path, until: str = "EOF\n") -> str:
    for _ in range(250):
        if path.exists() and path.read_text().endswith(until):
            break
        time.sleep(0.02)
    return path.read_text() if path.exists() else ""


def test_the_splash_stays_until_the_desktop_window_is_shown(splash, desktop, monkeypatch):
    from tgzr.edge.desktop_common import startup

    def install(_desktop, version, index, links, progress):
        progress("Installed 92 packages, compiling...")
        desktop["version"] = "0.308"
        return 0

    def run_desktop(_desktop, argv):
        assert _record(splash, until="start\n").endswith("start\n")
        assert "EOF" not in splash.read_text()  # still shown while the desktop starts
        startup.shown()  # the window is on screen
        assert _record(splash) == "line Installed 92 packages, compiling...\nstart\nEOF\n"
        desktop["runs"].append(argv)
        return 0

    monkeypatch.setattr(launcher, "install", install)
    monkeypatch.setattr(launcher, "run_desktop", run_desktop)
    assert launcher.main("qt", argv=[]) == 0
    assert desktop["runs"] == [[]]


def test_the_splash_closes_when_the_desktop_returns_without_a_window(splash, desktop, monkeypatch):
    def install(_desktop, version, index, links, progress):
        desktop["version"] = "0.308"
        return 0

    monkeypatch.setattr(launcher, "install", install)  # run_desktop: recorded, no window
    assert launcher.main("qt", argv=[]) == 0
    assert _record(splash) == "start\nEOF\n"


def test_a_failed_install_is_shown_on_the_splash(splash, desktop, monkeypatch):
    def install(_desktop, version, index, links, progress):
        progress("error: No solution found")
        return 2

    monkeypatch.setattr(launcher, "install", install)
    assert launcher.main("qt", argv=[]) == 2  # returns once the splash is closed
    assert splash.read_text() == "line error: No solution found\nfail error: No solution found\nEOF\n"
    assert desktop["runs"] == []


def test_without_a_splash_the_install_shows_on_the_console(desktop, tmp_path, monkeypatch, capsys):
    real = launcher.SplashProcess.start.__func__  # type: ignore[attr-defined]
    cmd = fake_splash(tmp_path, ready=False)
    monkeypatch.setattr(
        launcher.SplashProcess, "start", classmethod(lambda cls, v, log, command=None: real(cls, v, log, cmd))
    )
    monkeypatch.setattr(launcher, "log_file", lambda: tmp_path / "tgzr-install.log")
    monkeypatch.setattr(launcher, "install", lambda d, v, i, links, progress: progress("Installed 1 package") or 1)
    assert launcher.main("qt", argv=[]) == 1
    assert "tgzr: Installed 1 package" in capsys.readouterr().err


def test_uv_compiles_bytecode_during_the_install():
    assert "--compile-bytecode" in launcher.install_command(QT, "0.309", "https://idx/simple", [])
    assert launcher.friendly("Installed 92 packages in 2.1s") == "Installed 92 packages, compiling..."


# -- tgzr self update --------------------------------------------------------------------------


@pytest.fixture
def updating(monkeypatch, tmp_path):
    """``uv pip install --upgrade`` recorded; it makes the newest version 0.309."""
    state = {"version": "0.308", "commands": [], "code": 0}

    def run_uv(cmd, progress, log):
        assert Path(cmd[0]).is_file() and Path(cmd[0]).parent != Path(real_uv).parent  # a copy
        state["commands"].append(cmd[1:])
        state["version"] = "0.309" if state["code"] == 0 else state["version"]
        return state["code"]

    from uv import find_uv_bin

    real_uv = find_uv_bin()
    monkeypatch.setattr(launcher, "run_uv", run_uv)
    monkeypatch.setattr(launcher, "installed", lambda dist: state["version"])
    monkeypatch.setattr(launcher, "log_file", lambda: tmp_path / "tgzr-install.log")
    monkeypatch.setattr(launcher, "run_desktop", lambda *a: pytest.fail("the desktop is not loaded"))
    monkeypatch.setattr(update, "running_here", lambda: False)
    return state


def test_self_update_installs_the_newest_with_the_same_window(updating, capsys):
    for argv in (["self", "update"], ["--home-dir", "/h", "self", "update"]):
        assert launcher.main("rust", index_url="https://i.example/", find_links=["/w"], argv=argv) == 0
    cmd = updating["commands"][0]
    assert cmd[:2] == ["pip", "install"] and "--upgrade" in cmd
    assert "tgzr.edge.bootstrap" in cmd and "tgzr.edge.desktop_rust" in cmd and "tgzr.edge.desktop_qt" not in cmd
    assert cmd[cmd.index("--index-url") + 1] == "https://i.example/" and cmd[cmd.index("--find-links") + 1] == "/w"
    err = capsys.readouterr().err
    assert "TGZR 0.308 is now TGZR 0.309" in err and "0.309 is already the newest" in err


def test_self_update_failing_says_where_to_look(updating, capsys, tmp_path):
    updating["code"] = 2
    assert launcher.main("qt", argv=["self", "update"]) == 2
    assert f"see {tmp_path / 'tgzr-install.log'}" in capsys.readouterr().err
    assert not (tmp_path / "tgzr-install.log.lock").exists()


def test_self_update_refuses_while_tgzr_runs(updating, monkeypatch, capsys):
    monkeypatch.setattr(update, "running_here", lambda: True)
    assert launcher.main("qt", argv=["self", "update"]) == 1
    assert updating["commands"] == [] and "quit it" in capsys.readouterr().err


def test_running_here_sees_only_other_processes_of_the_environment(tmp_path):
    here = tmp_path / "env"
    inside, outside = str(here / "bin" / "python"), str(tmp_path / "env2" / "bin" / "python")
    assert update.running_here(str(here), lambda: [(-5, inside)])
    assert not update.running_here(str(here), lambda: [(os.getpid(), inside), (-5, outside)])


def test_running_here_sees_a_real_process_of_a_virtual_environment(tmp_path):
    import subprocess
    import venv

    venv.create(tmp_path / "env", with_pip=False)  # as PyApp makes it: its python is a link, or a starter
    folder = "Scripts" if sys.platform == "win32" else "bin"
    python = tmp_path / "env" / folder / ("python.exe" if sys.platform == "win32" else "python")
    assert not update.running_here(str(tmp_path / "env"))
    process = subprocess.Popen([str(python), "-c", "input()"], stdin=subprocess.PIPE)
    try:
        for _ in range(50):
            if update.running_here(str(tmp_path / "env")):
                break
            time.sleep(0.1)
        else:
            pytest.fail("not seen")
    finally:
        process.communicate(b"\n")

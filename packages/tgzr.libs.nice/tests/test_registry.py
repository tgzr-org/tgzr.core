import builtins
import subprocess
import sys

from tgzr.libs.nice.data.sortable import Sortable
from tgzr.libs.nice.demo import app
from tgzr.libs.nice.demo.registry import discover


def test_discover_finds_sortable_with_demo_and_help():
    entries = {(e.module_path, e.name): e for e in discover()}
    entry = entries[("data.sortable", "Sortable")]
    assert entry.cls is Sortable
    assert entry.group == "data"
    assert entry.route == "/data.sortable/Sortable"
    assert entry.import_line == "from tgzr.libs.nice.data.sortable import Sortable"
    assert callable(entry.demo)
    assert entry.help and "on_change" in entry.help
    assert entry.summary.startswith("A flex container")


def test_importing_the_package_does_not_import_nicegui():
    code = (
        "import sys, tgzr.libs.nice, tgzr.libs.nice.controls, tgzr.libs.nice.data, tgzr.libs.nice.layout, tgzr.libs.nice.tools; "
        "assert 'nicegui' not in sys.modules"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_demo_script_without_nicegui_explains_the_extra(monkeypatch, capsys):
    real_import = builtins.__import__

    def no_nicegui(name, *args, **kwargs):
        if name == "nicegui" or name.startswith("nicegui."):
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_nicegui)
    assert app.main(["--no-show"]) == 1
    assert "tgzr.libs.nice[demo]" in capsys.readouterr().err


def test_discover_lists_tools_with_a_demo():
    entries = {(e.module_path, e.name): e for e in discover()}
    tool = entries[("tools.remote_ui", "remote_ui")]
    assert tool.cls is None and tool.group == "tools"
    assert tool.import_line == "from tgzr.libs.nice.tools import remote_ui"
    assert tool.route == "/tools.remote_ui/remote_ui"
    assert callable(tool.demo) and "Responses" in tool.help
    assert tool.summary.startswith("remote_ui: a backend builds a UI")

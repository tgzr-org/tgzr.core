"""The deprecated name: it re-exports ``blender_appui`` and prints a deprecation warning when loaded."""

from __future__ import annotations

import subprocess
import sys


def test_loading_the_old_name_prints_a_deprecation_and_gives_the_new_code():
    code = (
        "from tgzr.edge.native_apps import blender_ui, blender_appui\n"
        "assert blender_ui.BlenderUI is blender_appui.BlenderUI\n"
        "assert blender_ui.SERVICES.provisions() == [] or not blender_ui.SERVICES.provisions()\n"
    )
    done = subprocess.run([sys.executable, "-W", "ignore", "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert "blender_ui is deprecated" in done.stderr and "blender_appui" in done.stderr

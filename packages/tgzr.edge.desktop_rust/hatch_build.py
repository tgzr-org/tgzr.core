"""One wheel per system, each with the window's program (tools/release.py builds them).

``TGZR_WINDOW_PROGRAM`` names the built program and ``TGZR_WINDOW_PLATFORM`` the wheel's
platform tag. Without them (a development install) the wheel has no program: the window then
says how to get one.
"""

import os
from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface  # pyright: ignore[reportMissingImports]


class WindowProgram(BuildHookInterface):
    def initialize(self, version, build_data):
        program, platform = os.environ.get("TGZR_WINDOW_PROGRAM"), os.environ.get("TGZR_WINDOW_PLATFORM")
        if version == "editable" or not (program or platform):
            return
        if not program or not platform or not Path(program).is_file():
            raise ValueError("give both TGZR_WINDOW_PROGRAM (an existing file) and TGZR_WINDOW_PLATFORM")
        name = "tgzr-desktop-window" + (".exe" if platform.startswith("win") else "")
        build_data["force_include"][program] = f"tgzr/edge/desktop_rust/bin/{name}"
        build_data["pure_python"] = False
        build_data["tag"] = f"py3-none-{platform}"

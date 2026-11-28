"""tgzr.libs.plugins imports with the standard library and packaging only (V3-D50)."""

from __future__ import annotations

import subprocess
import sys

HEAVY = ("httpx", "pydantic", "tomlkit", "uv", "tgzr.libs.package_management")


def test_imports_without_the_package_management_dependencies():
    code = (
        f"import sys, tgzr.libs.plugins\nheavy = [m for m in {HEAVY!r} if m in sys.modules]\nassert not heavy, heavy\n"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr

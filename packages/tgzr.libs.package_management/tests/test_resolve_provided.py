"""A DCC's bundled packages resolve without the index carrying their versions (V3-D57):
compile_lock offers them to uv as placeholder wheels, pins them and leaves them out of the lock."""

from __future__ import annotations

import zipfile

import pytest
from pm_wheels import make_wheel
from tgzr.libs.package_management.resolve import ResolutionError, Target, compile_lock, placeholder_wheel

TARGET = Target("3.13", "x86_64-unknown-linux-gnu")


@pytest.fixture
def index(tmp_path):
    """A local index with packaging 26.0 only (as the beta index: no 25.0)."""
    folder = tmp_path / "index"
    folder.mkdir()
    make_wheel(folder, "packaging", "26.0")
    make_wheel(folder, "studio-tool", "1.0", requires=("packaging>=24",))
    make_wheel(folder, "studio-new", "1.0", requires=("packaging>=26",))
    return str(folder)


def test_a_bundled_version_the_index_lacks_still_resolves(index):
    lock = compile_lock(["studio-tool"], TARGET, find_links=[index], provided={"packaging": "25.0"})
    assert lock.pins == {"studio-tool": "1.0"}  # packaging: the DCC's own, never installed
    assert "# provided: packaging==25.0" in lock.text and "packaging==" not in lock.text.split("# uv-version")[1]


def test_a_requirement_the_bundled_version_does_not_meet_fails_with_uvs_reason(index):
    with pytest.raises(ResolutionError, match="packaging"):
        compile_lock(["studio-new"], TARGET, find_links=[index], provided={"packaging": "25.0"})


def test_the_placeholder_is_metadata_only(tmp_path):
    wheel = placeholder_wheel(tmp_path, "typing-extensions", "4.14.1")
    assert wheel.name == "typing_extensions-4.14.1-py3-none-any.whl"
    with zipfile.ZipFile(wheel) as z:
        names = sorted(z.namelist())
        metadata = z.read("typing_extensions-4.14.1.dist-info/METADATA").decode()
    assert names == [f"typing_extensions-4.14.1.dist-info/{n}" for n in ("METADATA", "RECORD", "WHEEL")]
    assert "Name: typing-extensions" in metadata and "Requires-Dist" not in metadata

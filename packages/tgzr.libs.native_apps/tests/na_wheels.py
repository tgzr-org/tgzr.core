"""Minimal wheels on disk, for building native app environments from a local folder."""

from __future__ import annotations

import base64
import hashlib
import zipfile
from pathlib import Path


def make_wheel(folder: Path, name: str, version: str, requires: tuple[str, ...] = ()) -> Path:
    dist = name.replace("-", "_").replace(".", "_")
    info = f"{dist}-{version}.dist-info"
    metadata = f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n" + "".join(
        f"Requires-Dist: {r}\n" for r in requires
    )
    wheel = "Wheel-Version: 1.0\nGenerator: tests\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    path = folder / f"{dist}-{version}-py3-none-any.whl"
    files = {f"{dist}/__init__.py": "", f"{info}/METADATA": metadata, f"{info}/WHEEL": wheel}
    # A real RECORD: some uv versions uninstall only the files it lists.
    record = "".join(f"{name},{_hash(data)},{len(data.encode())}\n" for name, data in files.items())
    record += f"{info}/RECORD,,\n"
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
        z.writestr(f"{info}/RECORD", record)
    return path


def _hash(data: str) -> str:
    digest = hashlib.sha256(data.encode()).digest()
    return "sha256=" + base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


# An in-tree PEP 517/660 backend: standard library only, so an editable install needs no index.
_BACKEND = """
import base64, hashlib, os, zipfile

NAME, VERSION, REQUIRES, ENTRY_POINTS = {name!r}, {version!r}, {requires!r}, {entry_points!r}
DIST = NAME.replace("-", "_").replace(".", "_")
INFO = DIST + "-" + VERSION + ".dist-info"
HERE = os.path.dirname(os.path.abspath(__file__))


def _files():
    metadata = "Metadata-Version: 2.1\\nName: %s\\nVersion: %s\\n" % (NAME, VERSION)
    metadata += "".join("Requires-Dist: %s\\n" % r for r in REQUIRES)
    out = {{
        INFO + "/METADATA": metadata,
        INFO + "/WHEEL": "Wheel-Version: 1.0\\nGenerator: tests\\nRoot-Is-Purelib: true\\nTag: py3-none-any\\n",
    }}
    if ENTRY_POINTS:
        out[INFO + "/entry_points.txt"] = ENTRY_POINTS
    return out


def get_requires_for_build_editable(config_settings=None):
    return []


def prepare_metadata_for_build_editable(metadata_directory, config_settings=None):
    for name, data in _files().items():
        path = os.path.join(metadata_directory, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(data)
    return INFO


def build_editable(wheel_directory, config_settings=None, metadata_directory=None):
    files = _files()
    files[DIST + ".pth"] = os.path.join(HERE, "src") + "\\n"

    def h(d):
        return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(d.encode()).digest()).rstrip(b"=").decode()

    record = "".join("%s,%s,%d\\n" % (n, h(d), len(d.encode())) for n, d in files.items()) + INFO + "/RECORD,,\\n"
    wheel = DIST + "-" + VERSION + "-py3-none-any.whl"
    with zipfile.ZipFile(os.path.join(wheel_directory, wheel), "w") as z:
        for n, d in files.items():
            z.writestr(n, d)
        z.writestr(INFO + "/RECORD", record)
    return wheel
"""


def make_project(
    folder: Path,
    name: str,
    version: str = "0.1.0",
    *,
    requires: tuple[str, ...] = (),
    code: str = "",
    entry_points: str = "",
) -> Path:
    """A project folder (``src/<dist>/__init__.py`` holding ``code``) that installs editable
    without an index: its build backend is in the folder."""
    dist = name.replace("-", "_").replace(".", "_")
    (folder / "src" / dist).mkdir(parents=True)
    (folder / "src" / dist / "__init__.py").write_text(code)
    (folder / "test_backend.py").write_text(
        _BACKEND.format(name=name, version=version, requires=list(requires), entry_points=entry_points)
    )
    (folder / "pyproject.toml").write_text(
        f'[project]\nname = "{name}"\nversion = "{version}"\ndependencies = {list(requires)!r}\n\n'
        '[build-system]\nrequires = []\nbuild-backend = "test_backend"\nbackend-path = ["."]\n'
    )
    return folder

"""A publisher may have several indexes (an index inheriting another one), the first its main
one; modules locked from another index are pinned to it (``modules pin``, and by ``install``)."""

from __future__ import annotations

import json

import pytest
from tgzr.orgs.org import installer
from tgzr.orgs.org.modules import Module
from tgzr.orgs.org.modules.loader import ModuleLoadError, check_provenance
from tgzr.orgs.org.settings import OrgSettings

TGZR, STUDIO = "https://pi.example/tgzr/beta", "https://pi.example/studio/beta"
MOD = Module("messages", "1.0", publisher="platform")


def _settings(**trusted) -> OrgSettings:
    return OrgSettings(name="Acme", trusted_publishers=trusted)


def test_a_publisher_lists_its_indexes_its_main_one_first():
    s = _settings(platform=[TGZR, STUDIO], studio=STUDIO)
    assert s.publisher_indexes("platform") == [TGZR, STUDIO]
    assert s.publisher_indexes("studio") == [STUDIO] and s.publisher_indexes("nobody") == []
    assert s.trusted_indexes() == [TGZR, STUDIO]


def test_a_module_may_come_from_any_of_its_publishers_indexes():
    lock = {"tgzr-orgs-modules-messages": {"registry": STUDIO + "/"}}
    assert check_provenance(MOD, "tgzr.orgs.modules.messages", _settings(platform=[TGZR, STUDIO]), lock)
    with pytest.raises(ModuleLoadError, match=r"must come from 'https://pi.example/tgzr/beta', but"):
        check_provenance(MOD, "tgzr.orgs.modules.messages", _settings(platform=TGZR), lock)


def test_the_settings_take_the_list_form_from_the_environment(monkeypatch):
    monkeypatch.setenv("TGZR_ORG_TRUSTED_PUBLISHERS", json.dumps({"platform": [TGZR, STUDIO], "studio": STUDIO}))
    s = OrgSettings(name="Acme")
    assert s.publisher_indexes("platform") == [TGZR, STUDIO] and s.publisher_indexes("studio") == [STUDIO]


class _Project:
    def __init__(self, path):
        self.pyproject_path = path / "pyproject.toml"
        self.locked = self.synced = 0

    def lock(self):
        self.locked += 1

    def sync(self):
        self.synced += 1


PYPROJECT = """\
[project]
name = "acme-org"
version = "0.0.0"
dependencies = ["tgzr.orgs.modules.messages[org]", "studio.tools[org]"]

[tool.uv.sources]
"tgzr.orgs.modules.messages" = { index = "studio" }

[[tool.uv.index]]
name = "studio"
url = "https://pi.example/studio/beta"
default = true
"""


def test_modules_locked_from_another_index_are_pinned_to_their_publishers_main_one(tmp_path, monkeypatch):
    # platform trusts tgzr/beta only (the setting the check refused the studio index under)
    rows = [
        {
            "namespace": "messages",
            "dist": "tgzr.orgs.modules.messages",
            "publisher": "platform",
            "registry": STUDIO,
            "indexes": [TGZR],
        },
        {"namespace": "tools", "dist": "studio.tools", "publisher": "studio", "registry": STUDIO, "indexes": [STUDIO]},
        {"namespace": "local", "dist": "local.mod", "publisher": "platform", "registry": None, "indexes": [TGZR]},
    ]
    monkeypatch.setattr(installer, "_org", lambda project, *args: (True, json.dumps(rows)))
    project = _Project(tmp_path)
    project.pyproject_path.write_text(PYPROJECT)
    lines = installer._pin_publishers(project)  # type: ignore[arg-type]
    assert lines == [f"pinned tgzr.orgs.modules.messages (messages, publisher platform) to {TGZR} (was {STUDIO})"]
    import tomllib

    uv = tomllib.loads(project.pyproject_path.read_text())["tool"]["uv"]
    assert uv["sources"] == {"tgzr-orgs-modules-messages": {"index": "publisher-platform"}}  # the old pin replaced
    assert {"name": "publisher-platform", "url": TGZR, "explicit": True} in uv["index"]
    assert project.locked == project.synced == 1
    monkeypatch.setattr(installer, "_org", lambda project, *args: (True, "[]"))
    assert installer._pin_publishers(project) == [] and project.locked == 1  # nothing to pin: untouched


def test_a_module_allowed_but_not_from_the_main_index_is_pinned_too(tmp_path, monkeypatch):
    """platform trusts both indexes (the studio one inherits tgzr's): pin still moves a module
    locked from the studio index to the main one, so the setting can go back to the main index."""
    rows = [
        {
            "namespace": "messages",
            "dist": "tgzr.orgs.modules.messages",
            "publisher": "platform",
            "registry": STUDIO + "/",
            "indexes": [TGZR, STUDIO],
        },
        {
            "namespace": "tasks",
            "dist": "tgzr.orgs.modules.tasks",
            "publisher": "platform",
            "registry": TGZR,
            "indexes": [TGZR, STUDIO],
        },
    ]
    monkeypatch.setattr(installer, "_org", lambda project, *args: (True, json.dumps(rows)))
    project = _Project(tmp_path)
    project.pyproject_path.write_text(PYPROJECT)
    lines = installer._pin_publishers(project)  # type: ignore[arg-type]
    assert lines == [f"pinned tgzr.orgs.modules.messages (messages, publisher platform) to {TGZR} (was {STUDIO}/)"]
    assert installer.needs_pin(STUDIO, [TGZR, STUDIO]) and not installer.needs_pin(TGZR + "/", [TGZR, STUDIO])
    assert not installer.needs_pin(None, [TGZR]) and not installer.needs_pin(STUDIO, [])

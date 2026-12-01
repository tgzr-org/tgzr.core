"""A host reports its DCC installs to the org (V3-D57): from the launcher catalog of the
org root's `launchers` environment (V3-D60), sent as one set."""

from __future__ import annotations

import sys
from pathlib import Path

from dcc_fakes import FakeLauncher
from tgzr.dcc.core.catalog import build_catalog
from tgzr.dcc.core.registry import ProbeCache
from tgzr.edge.agent import cli
from tgzr.edge.agent.dcc import farm_dccs


def test_every_install_is_described(tmp_path):
    a, b = tmp_path / "blender-5.3", tmp_path / "blender-4.2"
    a.touch()
    b.touch()
    desc = FakeLauncher({a: "5.3.0", b: "4.2.0"})
    dccs = farm_dccs(build_catalog({"fakedcc": desc}, ProbeCache(tmp_path / "home")))
    assert sorted(d["version"] for d in dccs) == ["4.2.0", "5.3.0"]
    one = dccs[0]
    assert one["name"] == "fakedcc" and one["python_version"] == f"{sys.version_info.major}.{sys.version_info.minor}"
    assert one["python_platform"] and isinstance(one["provided"], dict)


class R:
    def __init__(self, body):
        self.body = body

    def raise_for_status(self):
        pass

    def json(self):
        return self.body


def test_the_report_probes_with_the_org_launchers_lock_and_goes_as_one_set(tmp_path, monkeypatch):
    sent = []

    class Http:
        def post(self, url, json):
            sent.append((url, json))
            if url.endswith("/hosts/me/launchers"):
                return R({"lock_hash": "l" * 64, "lock_text": "# lock\n", "error": None})
            return R({"changed": False})

    exe = tmp_path / "blender-5.3"
    exe.touch()
    asked = []

    class Client:
        def launchers(self, body):
            asked.append(body)
            catalog = build_catalog({"blender": FakeLauncher({exe: "5.3.0"})}, ProbeCache(tmp_path / "home"))
            return catalog.model_dump(mode="json")

    monkeypatch.setattr(cli, "_client", lambda home: Client())
    msg = cli._report_dccs(Http(), "https://org.test", Path(tmp_path))
    assert asked == [{"org": "https://org.test", "lock_hash": "l" * 64, "lock_text": "# lock\n"}]
    assert sent[0][0] == "https://org.test/hosts/me/launchers" and set(sent[0][1]) == {
        "python_version",
        "python_platform",
    }
    url, body = sent[1]
    assert url == "https://org.test/hosts/me/dccs" and [d["version"] for d in body["dccs"]] == ["5.3.0"]
    assert msg == "DCC installs reported to https://org.test: blender 5.3.0 (unchanged)"

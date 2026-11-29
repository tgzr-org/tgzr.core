"""A host reports its DCC installs to the org (V3-D57): probed (cached), sent as one set."""

from __future__ import annotations

import sys
from pathlib import Path

from dcc_fakes import FakeDescriptor
from tgzr.edge.agent.cli import _report_dccs
from tgzr.edge.agent.dcc import farm_dccs


def test_every_install_is_probed_and_described(tmp_path):
    a, b = tmp_path / "blender-5.3", tmp_path / "blender-4.2"
    a.touch()
    b.touch()
    desc = FakeDescriptor({a: "5.3.0", b: "4.2.0"})
    dccs = farm_dccs(tmp_path / "home", {"fakedcc": desc})
    assert sorted(d["version"] for d in dccs) == ["4.2.0", "5.3.0"]
    one = dccs[0]
    assert one["name"] == "fakedcc" and one["python_version"] == f"{sys.version_info.major}.{sys.version_info.minor}"
    assert one["python_platform"] and isinstance(one["provided"], dict)
    farm_dccs(tmp_path / "home", {"fakedcc": desc})
    assert desc.probes == 2  # the second report reads the probe cache


def test_the_report_goes_to_the_org_as_one_set(tmp_path, monkeypatch):
    sent = []

    class Http:
        def post(self, url, json):
            sent.append((url, json))

            class R:
                def raise_for_status(self):
                    pass

                def json(self):
                    return {"changed": False}

            return R()

    monkeypatch.setattr(
        "tgzr.edge.agent.dcc.farm_dccs",
        lambda home: [
            {"name": "blender", "version": "5.3.0", "python_version": "3.13", "python_platform": "p", "provided": {}}
        ],
    )
    msg = _report_dccs(Http(), "https://org.test", Path(tmp_path))
    assert sent == [
        (
            "https://org.test/hosts/me/dccs",
            {
                "dccs": [
                    {
                        "name": "blender",
                        "version": "5.3.0",
                        "python_version": "3.13",
                        "python_platform": "p",
                        "provided": {},
                    }
                ]
            },
        )
    ]
    assert msg == "DCC installs reported to https://org.test: blender 5.3.0 (unchanged)"

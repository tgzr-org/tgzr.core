"""Building chain venvs with uv, from local wheels."""

from __future__ import annotations

import sys

import pytest
from hm_wheels import make_wheel
from tgzr.edge.home_manager import BuildError, ClientSpec, Home, InstallStep, UserPackages, build_pyproject
from tgzr.libs.package_management import pip_list

pytestmark = pytest.mark.slow


def test_build_steps_then_failure_cleans_up(tmp_path):
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    make_wheel(wheels, "fake-client", "0.1.0")
    make_wheel(wheels, "plugin-a", "1.0")
    chain = Home.create(tmp_path / "home").add_org("https://org.test").client("fake-client")
    spec = ClientSpec("fake-client", ">=0.1,<1", find_links=(str(wheels),))
    org_pins = InstallStep(("plugin-a==1.0",), find_links=(str(wheels),), no_index=True)
    first = spec.install_step()
    first = InstallStep(first.requirements, first.index_urls, first.find_links, first.editable, no_index=True)
    v1 = chain.build([first, org_pins])
    assert v1.number == 1 and v1.python.exists()
    assert v1.python.parent.parent == v1.path / ".venv"
    assert pip_list(v1.python) == {"fake-client": "0.1.0", "plugin-a": "1.0"}
    project = v1.project
    assert project.locked() == {"fake-client": "0.1.0", "plugin-a": "1.0"}
    pyproject = project.load()
    assert pyproject.project.name == "fake_client-venv"
    assert pyproject.project.requires_python == f"=={sys.version_info.major}.{sys.version_info.minor}.*"
    assert pyproject.project.dependencies == ["fake-client>=0.1,<1", "plugin-a==1.0"]
    with pytest.raises(BuildError, match="uv sync failed"):
        chain.build([InstallStep(("nothing-like-this==9",), find_links=(str(wheels),), no_index=True)])
    assert chain.names() == ["1"]  # the failed folder is gone
    assert chain.next_number() == 2


def test_build_reports_progress(tmp_path):
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    make_wheel(wheels, "fake-client", "0.1.0")
    chain = Home.create(tmp_path / "home").add_org("https://org.test").client("fake-client")
    events = []
    chain.build([InstallStep(("fake-client",), find_links=(str(wheels),), no_index=True)], on_event=events.append)
    assert " + fake-client==0.1.0" in [e.line for e in events]


def test_build_pyproject_indexes_and_sources(tmp_path):
    local = tmp_path / "client-src"
    local.mkdir()
    (local / "pyproject.toml").write_text('[project]\nname = "Fake.Client"\nversion = "0.1"\n')
    client = InstallStep(("extra-a",), ("https://client.index",), editable=(str(local),))
    org = InstallStep(("plugin-a==1.0",), ("https://org.index", "https://client.index"), ("/wheels",))
    pp = build_pyproject("fake-client-venv", [client, org])
    assert pp.project.dependencies == ["extra-a", "Fake.Client", "plugin-a==1.0"]
    assert pp.uv.package is False
    assert [(i.url, i.default) for i in pp.uv.index] == [("https://client.index", None), ("https://org.index", True)]
    assert pp.uv.no_index is None and pp.uv.find_links == ["/wheels"]
    assert pp.uv.sources["Fake.Client"].editable is True
    assert pp.uv.environments and sys.platform in pp.uv.environments[0]

    # a step on PyPI keeps PyPI as the last resort
    pp = build_pyproject("x", [InstallStep(("client",)), org])
    assert all(i.default is None for i in pp.uv.index)
    # only find-links
    pp = build_pyproject("x", [InstallStep(("client",), find_links=("/w",), no_index=True)])
    assert pp.uv.no_index is True and pp.uv.index == []

    with pytest.raises(ValueError, match="no \\[project\\] name"):
        build_pyproject("x", [InstallStep(editable=(str(tmp_path),))])


def test_resolve_then_build_from_its_lock(tmp_path):
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    make_wheel(wheels, "fake-client", "0.1.0")
    make_wheel(wheels, "plugin-a", "1.0")
    chain = Home.create(tmp_path / "home").add_org("https://org.test").client("fake-client")
    client = InstallStep(("fake-client",), find_links=(str(wheels),), no_index=True)
    v1 = chain.build([client])
    before = sorted(p.name for p in chain.path.iterdir())
    files = {f.name: f.read_bytes() for f in v1.path.iterdir() if f.is_file()}

    user = UserPackages(("plugin-a",)).install_step(find_links=(str(wheels),))
    assert user.no_index
    res = chain.resolve([client, user])
    assert res.locked == {"fake-client": "0.1.0", "plugin-a": "1.0"}
    # nothing is left behind and venv 1 is untouched
    assert sorted(p.name for p in chain.path.iterdir()) == before
    assert {f.name: f.read_bytes() for f in v1.path.iterdir() if f.is_file()} == files

    v2 = chain.build([client, user], lock_text=res.lock_text)
    assert pip_list(v2.python) == res.locked
    assert v2.project.lock_path.read_text(encoding="utf-8") == res.lock_text

    # a lock that no longer fits the steps is refused
    with pytest.raises(BuildError, match="uv sync failed"):
        chain.build([client], lock_text=res.lock_text)
    with pytest.raises(BuildError, match="uv lock failed"):
        chain.resolve([client, InstallStep(("nothing-like-this==9",), find_links=(str(wheels),), no_index=True)])
    assert sorted(p.name for p in chain.path.iterdir() if p.name.startswith(".resolve")) == []


def test_user_packages_file(tmp_path):
    chain = Home.create(tmp_path / "home").add_org("https://org.test").client("fake-client")
    chain.path.mkdir(parents=True, exist_ok=True)
    assert chain.user_packages == UserPackages() and not chain.user_packages
    chain.save_user_packages(UserPackages(("a>=1",), ("/src/b",)))
    assert chain.user_packages == UserPackages(("a>=1",), ("/src/b",))
    step = chain.user_packages.install_step(("https://org.index",))
    assert step == InstallStep(("a>=1",), ("https://org.index",), (), ("/src/b",))
    with pytest.raises(ValueError, match="list of strings"):
        UserPackages.from_json({"requirements": "a"})

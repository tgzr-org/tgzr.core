"""`ci` and `image` (V3-D46): the checks, their order and summary, the image plans. Commands
are recorded by a fake runner: nothing heavy runs here."""

from __future__ import annotations

from pathlib import Path

import pytest
from tgzr.tools.devops import ci, image
from tgzr.tools.devops.cli import _checks_to_run, main

REPO = ci.find_repo(Path(__file__))


def test_find_repo_from_inside_and_outside(tmp_path):
    assert (REPO / "tools" / "release.py").is_file()
    assert ci.find_repo(REPO / "packages" / "tgzr.tools.devops") == REPO
    with pytest.raises(ci.CiError, match="not in a tgzr.core checkout"):
        ci.find_repo(tmp_path)


def test_every_check_is_defined_and_the_defaults_leave_out_the_long_ones():
    checks = ci.build_checks(REPO)
    assert set(checks) == set(ci.CHECKS)
    assert "audit" not in ci.DEFAULT_CHECKS and "blender" not in ci.DEFAULT_CHECKS
    assert checks["test"].env == {"TGZR_REQUIRE_PG": "1"}
    assert checks["test"].commands == [["uv", "run", "pytest", "-m", "not slow", "-q"]]
    slow = ci.build_checks(REPO, slow=True, require_pg=False, pg_url="postgresql://x")["test"]
    assert slow.commands[0][3:5] == ["-m", "slow"] and slow.env == {"TGZR_TEST_PG_URL": "postgresql://x"}


def test_checks_to_run():
    assert _checks_to_run([], slow=False, blender=False, audit=False) == list(ci.DEFAULT_CHECKS)
    assert _checks_to_run(["lint"], slow=True, blender=True, audit=True) == ["lint", "blender", "audit", "test-slow"]
    with pytest.raises(ci.CiError, match="unknown checks"):
        _checks_to_run(["nope"], slow=False, blender=False, audit=False)


def test_run_checks_stops_at_the_first_failure_unless_keep_going():
    calls = []

    def runner(argv, cwd, env):
        calls.append(argv[0])
        return 1 if argv[0] == "bad" else 0

    checks = [ci.Check("a", "", [["ok"]]), ci.Check("b", "", [["bad"], ["never"]]), ci.Check("c", "", [["ok"]])]
    lines: list[str] = []
    assert ci.run_checks(REPO, checks, runner=runner, out=lines.append) == ["b"]
    assert calls == ["ok", "bad"]  # b's second command and c never ran
    assert "FAIL b" in "\n".join(lines) and "not run" in lines[-1]
    calls.clear()
    assert ci.run_checks(REPO, checks, runner=runner, out=lines.append, keep_going=True) == ["b"]
    assert calls == ["ok", "bad", "ok"]


def test_the_ci_command_fails_with_exit_code_1(monkeypatch):
    ran = []
    monkeypatch.setattr(ci, "run_checks", lambda repo, checks, **kw: ran.extend(c.name for c in checks) or ["lint"])
    with pytest.raises(SystemExit) as exc:
        main(["ci", "lint", "--repo-dir", str(REPO)])
    assert exc.value.code == 1 and ran == ["lint"]


def test_blender_archive_and_checksums():
    assert ci.blender_archive("5.3.0", "Linux") == "blender-5.3.0-linux-x64.tar.xz"
    assert ci.blender_archive("5.3.0", "Windows") == "blender-5.3.0-windows-x64.zip"
    with pytest.raises(ci.CiError, match="--blender"):
        ci.blender_archive("5.3.0", "Darwin")
    sums = "abc  blender-5.3.0-linux-x64.tar.xz\nDEF *blender-5.3.0-windows-x64.zip\n"
    assert ci.expected_sha256(sums, "blender-5.3.0-windows-x64.zip") == "def"
    with pytest.raises(ci.CiError, match="not listed"):
        ci.expected_sha256(sums, "other.zip")


def test_the_local_image_needs_the_org_and_its_workspace_dependencies():
    names = [p.name for p in image.local_closure(REPO)]
    assert "tgzr.orgs.org" in names and "tgzr.orgs.eventstore" in names and "tgzr.orgs.contract" in names
    assert not any(n.startswith(("tgzr.edge.", "tgzr.dcc.")) for n in names)  # no desktop, no DCC


def test_a_released_image_plan_matches_the_release_workflow():
    plan = image.plan_build(REPO, version="0.327", latest=True, push=True)
    build = plan.commands[0]
    assert plan.tags == ["ghcr.io/tgzr-org/tgzr-org:0.327", "ghcr.io/tgzr-org/tgzr-org:latest"]
    assert build[:2] == ["docker", "build"] and build[-1] == str(REPO / "deploy")
    assert "TGZR_ORG_VERSION=0.327" in build and f"TGZR_ORG_INDEX={image.DEFAULT_INDEX}" in build
    assert "org.opencontainers.image.version=0.327" in build
    assert plan.commands[1:] == [["docker", "push", t] for t in plan.tags]
    assert plan.wheels == []


def test_a_local_image_plan_builds_wheels_first():
    plan = image.plan_build(REPO, local=True)
    assert plan.tags == [image.LOCAL_IMAGE] and len(plan.commands) == 1
    assert str(REPO / "deploy" / "docker" / "Dockerfile.wheels") in plan.commands[0]
    assert plan.wheels and plan.wheels == image.local_closure(REPO)


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [({}, "--version X"), ({"version": "1.0", "local": True}, "--version X"), ({"version": "latest"}, "not a version")],
)
def test_an_image_needs_a_version_or_local(kwargs, error):
    with pytest.raises(ci.CiError, match=error):
        image.plan_build(REPO, **kwargs)

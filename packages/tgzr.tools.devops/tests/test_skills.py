from __future__ import annotations

import json
from pathlib import Path

import pytest
from tgzr.tools.devops import (
    MANIFEST_NAME,
    SkillConflict,
    SkillSource,
    check_distribution,
    check_skill,
    discover,
    sync,
    synced,
)
from tgzr.tools.devops.cli import main


def make_skill(root: Path, name: str, body: str = "Body.\n", description: str = "Does things.") -> Path:
    path = root / name
    path.mkdir(parents=True, exist_ok=True)
    (path / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {description}\n---\n\n{body}", encoding="utf-8")
    return path


def source(path: Path, version: str = "1.0") -> SkillSource:
    return SkillSource(path.name, path, "acme.pkg", version, "acme = acme.agent_skills")


# -- discovery --------------------------------------------------------------------


def test_discover_finds_this_package_skills():
    names = [s.name for s in discover(["tgzr.tools.devops"])]
    assert names == ["tgzr-getting-started", "tgzr-overview", "tgzr-packaging-release"]
    assert all(s.distribution == "tgzr.tools.devops" for s in discover(["tgzr-tools-devops"]))


def test_this_package_skills_are_valid():
    assert check_distribution("tgzr.tools.devops") == {}


# -- checking ---------------------------------------------------------------------


def test_a_valid_skill(tmp_path):
    body = "See [ref](references/more.md) and [docs](https://example.com).\n\n```python\nfrom tgzr.tools.devops import discover\n```\n"
    path = make_skill(tmp_path, "tgzr-ok", body)
    (path / "references").mkdir()
    (path / "references" / "more.md").write_text("more\n```python\nimport tgzr.tools.devops.skills\n```\n")
    assert check_skill(path) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("no frontmatter\n", "must start with a '---' frontmatter line"),
        ("---\nname: [unclosed\n---\n", "invalid frontmatter YAML"),
        ("---\ndescription: x\n---\n", "'name' is missing"),
        ("---\nname: other\ndescription: x\n---\n", "differs from the folder name"),
        ("---\nname: tgzr-bad\n---\n", "'description' is missing"),
        ("---\nname: tgzr-bad\ndescription: " + "x" * 1025 + "\n---\n", "at most 1024"),
    ],
)
def test_frontmatter_problems(tmp_path, text, expected):
    path = tmp_path / "tgzr-bad"
    path.mkdir()
    (path / "SKILL.md").write_text(text)
    problems = check_skill(path)
    assert any(expected in p for p in problems), problems


def test_name_rules(tmp_path):
    path = make_skill(tmp_path, "Tgzr_Bad")
    assert any("lowercase words joined by '-'" in p for p in check_skill(path))


def test_link_problems(tmp_path):
    body = "[gone](missing.md) [out](../other/SKILL.md) [anchor](#x) [mail](mailto:a@b.c)\n"
    problems = check_skill(make_skill(tmp_path, "tgzr-links", body))
    assert len(problems) == 2
    assert "points to a missing file" in problems[0] and "leaves the skill folder" in problems[1]


def test_links_inside_code_blocks_are_ignored(tmp_path):
    body = "```\n[not a link](nowhere.md)\n```\n"
    assert check_skill(make_skill(tmp_path, "tgzr-code-links", body)) == []


def test_code_problems(tmp_path):
    body = (
        "```python\nfrom tgzr.tools.devops import discover, no_such_name\n```\n"
        "```python\nimport tgzr.no_such_package\n```\n"
        "```python\ndef broken(:\n```\n"
        "```python no-check\nfrom tgzr.tools.devops import skipped\n```\n"
        "```python\nfrom acme_mine import anything  # not tgzr: not checked\nfrom tgzrx import y\n```\n"
        "```toml\n[not = python\n```\n"
    )
    problems = check_skill(make_skill(tmp_path, "tgzr-code", body))
    assert len(problems) == 3, problems
    assert "code block 1" in problems[0] and "has no 'no_such_name'" in problems[0]
    assert "code block 2" in problems[1] and "cannot import 'tgzr.no_such_package'" in problems[1]
    assert "code block 3" in problems[2] and "syntax error" in problems[2]


def test_submodule_import_by_from(tmp_path):
    body = "```python\nfrom tgzr.tools.devops import skills, cli\n```\n"
    assert check_skill(make_skill(tmp_path, "tgzr-sub", body)) == []


# -- syncing ----------------------------------------------------------------------


@pytest.fixture
def skills(tmp_path) -> Path:
    root = tmp_path / "src"
    make_skill(root, "tgzr-a")
    make_skill(root, "tgzr-b")
    (root / "tgzr-a" / "__pycache__").mkdir()
    (root / "tgzr-a" / "__pycache__" / "x.pyc").write_bytes(b"\0")
    return root


def test_sync_adds_then_leaves_unchanged(tmp_path, skills):
    targets = [tmp_path / "p" / ".claude/skills", tmp_path / "p" / ".agents/skills"]
    sources = [source(skills / "tgzr-a"), source(skills / "tgzr-b")]
    report = sync(sources, targets)
    for t in targets:
        assert report.added[t] == ["tgzr-a", "tgzr-b"]
        assert (t / "tgzr-a" / "SKILL.md").is_file()
        assert not (t / "tgzr-a" / "__pycache__").exists()
        manifest = json.loads((t / MANIFEST_NAME).read_text())
        assert manifest["skills"]["tgzr-a"]["distribution"] == "acme.pkg"
    report = sync(sources, targets)
    assert report.unchanged[targets[0]] == ["tgzr-a", "tgzr-b"] and report.added[targets[0]] == []


def test_sync_updates_a_new_version(tmp_path, skills):
    target = tmp_path / "t"
    sync([source(skills / "tgzr-a")], [target])
    (skills / "tgzr-a" / "SKILL.md").write_text("---\nname: tgzr-a\ndescription: v2\n---\nNew.\n")
    report = sync([source(skills / "tgzr-a", "2.0")], [target])
    assert report.updated[target] == ["tgzr-a"]
    assert "New." in (target / "tgzr-a" / "SKILL.md").read_text()
    assert synced(target)["tgzr-a"]["version"] == "2.0"


def test_sync_prunes_skills_whose_package_is_gone(tmp_path, skills):
    target = tmp_path / "t"
    sync([source(skills / "tgzr-a"), source(skills / "tgzr-b")], [target])
    report = sync([source(skills / "tgzr-a")], [target])
    assert report.removed[target] == ["tgzr-b"]
    assert not (target / "tgzr-b").exists()
    assert list(synced(target)) == ["tgzr-a"]


def test_sync_never_overwrites_what_it_did_not_write(tmp_path, skills):
    target = tmp_path / "t"
    make_skill(target, "tgzr-a", "mine\n")
    other = make_skill(target, "my-own-skill")
    with pytest.raises(SkillConflict, match="not written by tgzr.tools.devops"):
        sync([source(skills / "tgzr-a"), source(skills / "tgzr-b")], [target])
    assert "mine" in (target / "tgzr-a" / "SKILL.md").read_text()
    assert not (target / "tgzr-b").exists()  # nothing written
    sync([source(skills / "tgzr-b")], [target])
    assert other.exists()  # an unlisted skill is never pruned


def test_sync_refuses_a_hand_edited_skill_unless_forced(tmp_path, skills):
    target = tmp_path / "t"
    sync([source(skills / "tgzr-a")], [target])
    (target / "tgzr-a" / "SKILL.md").write_text("edited\n")
    with pytest.raises(SkillConflict, match="edited after the last sync"):
        sync([source(skills / "tgzr-a")], [target])
    sync([source(skills / "tgzr-a")], [target], force=True)
    assert "Body." in (target / "tgzr-a" / "SKILL.md").read_text()


def test_sync_checks_every_target_before_writing(tmp_path, skills):
    good, bad = tmp_path / "good", tmp_path / "bad"
    make_skill(bad, "tgzr-a")
    with pytest.raises(SkillConflict):
        sync([source(skills / "tgzr-a")], [good, bad])
    assert not good.exists()


def test_a_broken_manifest_is_an_error(tmp_path, skills):
    target = tmp_path / "t"
    target.mkdir()
    (target / MANIFEST_NAME).write_text("{not json")
    with pytest.raises(Exception, match="unreadable manifest"):
        sync([source(skills / "tgzr-a")], [target])


# -- CLI --------------------------------------------------------------------------


def test_cli_init_installs_getting_started(tmp_path, capsys):
    main(["skills", "init", "--target", str(tmp_path / "a"), "--target", str(tmp_path / "b")])
    for t in ("a", "b"):
        assert list(synced(tmp_path / t)) == ["tgzr-getting-started"]
    assert "added tgzr-getting-started" in capsys.readouterr().out


def test_cli_sync_needs_a_project(tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        main(["skills", "sync", "--project-dir", str(tmp_path)])
    assert exc.value.code == 2
    assert "has no pyproject.toml" in capsys.readouterr().err


def test_cli_sync_into_a_project(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'x'\n")
    monkeypatch.setenv("TGZR_DEVOPS_SKILLS__SYNC__PROJECT_DIR", str(tmp_path))  # env < flag < ...
    main(["skills", "sync"])
    names = set(synced(tmp_path / ".claude/skills"))
    assert {"tgzr-getting-started", "tgzr-overview", "tgzr-packaging-release"} <= names
    assert names == set(synced(tmp_path / ".agents/skills"))


def test_cli_check_passes(capsys):
    main(["skills", "check", "--distribution", "tgzr.tools.devops"])
    assert capsys.readouterr().out.count("ok") == 3


def test_a_version_change_alone_rewrites_nothing(tmp_path, skills):
    """Monorepo development versions change at every commit; the content decides."""
    target = tmp_path / "t"
    sync([source(skills / "tgzr-a", "3.0.0.dev1")], [target])
    report = sync([source(skills / "tgzr-a", "3.0.0.dev2")], [target])
    assert report.unchanged[target] == ["tgzr-a"]


def test_stale_reports_without_writing(tmp_path, skills):
    from tgzr.tools.devops.skills import stale

    target = tmp_path / "t"
    sources = [source(skills / "tgzr-a"), source(skills / "tgzr-b")]
    assert stale(sources, [target]) and not target.exists()
    sync(sources, [target])
    assert stale(sources, [target]) == []
    (skills / "tgzr-a" / "SKILL.md").write_text("---\nname: tgzr-a\ndescription: v2\n---\nNew.\n")
    problems = stale(sources, [target])
    assert len(problems) == 1 and "differs" in problems[0]
    assert "New." not in (target / "tgzr-a" / "SKILL.md").read_text()
    assert any("no longer ships" in p for p in stale(sources[1:], [target]))

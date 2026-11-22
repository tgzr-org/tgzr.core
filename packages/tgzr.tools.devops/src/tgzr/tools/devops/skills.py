"""Agent skills shipped by Python packages, discovered, checked and synced.

A package ships skills in a regular Python package (with an ``__init__.py``)
holding one folder per skill, each with a ``SKILL.md`` (the Agent Skills
format: YAML frontmatter with ``name`` and ``description``, then markdown)::

    src/tgzr/edge/nice_client/agent_skills/__init__.py
    src/tgzr/edge/nice_client/agent_skills/tgzr-nice-app/SKILL.md

and declares that package under the ``tgzr.agent_skills`` entry-point group::

    [project.entry-points."tgzr.agent_skills"]
    nice_client = "tgzr.edge.nice_client.agent_skills"

:func:`discover` finds every skill of the current environment, :func:`sync`
copies them into agent skill folders (``.claude/skills``, ``.agents/skills``),
and :func:`check_skill` validates one (the owner package's tests call
:func:`check_distribution`).

Each target folder gets a manifest (:data:`MANIFEST_NAME`) listing the skills
written there, with the distribution, version and content digest of each. A
sync replaces only those skills, removes the ones whose package is gone, and
refuses to overwrite a folder it did not write or a skill edited by hand.
"""

from __future__ import annotations

import ast
import hashlib
import importlib
import json
import re
import shutil
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from importlib.metadata import EntryPoint, entry_points
from pathlib import Path
from typing import Any

import yaml

__all__ = [
    "ENTRY_POINT_GROUP",
    "MANIFEST_NAME",
    "SKILL_FILE",
    "SkillConflict",
    "SkillError",
    "SkillSource",
    "SyncReport",
    "check_distribution",
    "check_skill",
    "discover",
    "read_frontmatter",
    "sync",
    "synced",
]

ENTRY_POINT_GROUP = "tgzr.agent_skills"
SKILL_FILE = "SKILL.md"
MANIFEST_NAME = ".tgzr-skills.json"
MANIFEST_FORMAT = 1

# The Agent Skills naming rules: lowercase letters, digits and single hyphens.
_NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
_NAME_MAX = 64
_DESCRIPTION_MAX = 1024
# Fenced code blocks: the info string, then the body.
_FENCE_RE = re.compile(r"^```([^\n`]*)\n(.*?)^```\s*$", re.MULTILINE | re.DOTALL)
# Inline markdown links and images: [text](target) / ![alt](target).
_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_IGNORED = shutil.ignore_patterns("__pycache__", "*.pyc", "__init__.py")


class SkillError(Exception):
    """A skill cannot be discovered, read or synced."""


class SkillConflict(SkillError):
    """Two skills share a name, or a sync would overwrite something it did not write."""


@dataclass(frozen=True)
class SkillSource:
    """One skill folder shipped by an installed distribution."""

    name: str
    path: Path
    distribution: str
    version: str
    entry_point: str

    @property
    def digest(self) -> str:
        return _tree_digest(self.path)


@dataclass
class SyncReport:
    """What :func:`sync` did, per target folder."""

    added: dict[Path, list[str]] = field(default_factory=dict)
    updated: dict[Path, list[str]] = field(default_factory=dict)
    unchanged: dict[Path, list[str]] = field(default_factory=dict)
    removed: dict[Path, list[str]] = field(default_factory=dict)

    def lines(self) -> list[str]:
        out: list[str] = []
        for label, per_target in (
            ("added", self.added),
            ("updated", self.updated),
            ("removed", self.removed),
            ("unchanged", self.unchanged),
        ):
            for target, names in per_target.items():
                if names:
                    out.append(f"{target}: {label} {', '.join(sorted(names))}")
        return out


# ---------------------------------------------------------------- discovery


def _skills_root(ep: EntryPoint) -> Path:
    if ep.attr:
        raise SkillError(
            f"entry point {ep.name!r} = {ep.value!r} ({ENTRY_POINT_GROUP}) must name a package, not an attribute"
        )
    try:
        module = importlib.import_module(ep.module)
    except Exception as exc:  # the owner package is broken: say which one
        raise SkillError(
            f"cannot import {ep.module!r} (entry point {ep.name!r} of {ENTRY_POINT_GROUP}): {exc}"
        ) from exc
    paths = list(getattr(module, "__path__", []))
    if not paths:
        raise SkillError(f"{ep.module!r} (entry point {ep.name!r}) is a module, it must be a package folder")
    return Path(paths[0])


def _skill_dirs(root: Path) -> list[Path]:
    return sorted(p for p in root.iterdir() if p.is_dir() and (p / SKILL_FILE).is_file())


def _canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def discover(distributions: Iterable[str] | None = None) -> list[SkillSource]:
    """Every skill declared under :data:`ENTRY_POINT_GROUP` in this environment,
    sorted by name; only those of ``distributions`` when given.

    Raises :class:`SkillConflict` when two skills share a name.
    """
    wanted = {_canonical(d) for d in distributions} if distributions is not None else None
    found: dict[str, SkillSource] = {}
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        dist = ep.dist
        dist_name = dist.name if dist is not None else "?"
        if wanted is not None and _canonical(dist_name) not in wanted:
            continue
        version = dist.version if dist is not None else "?"
        for path in _skill_dirs(_skills_root(ep)):
            source = SkillSource(path.name, path, dist_name, version, f"{ep.name} = {ep.value}")
            other = found.get(source.name)
            if other is not None and other.path != source.path:
                raise SkillConflict(
                    f"two skills are named {source.name!r}: {other.path} ({other.distribution}) "
                    f"and {source.path} ({source.distribution})"
                )
            found[source.name] = source
    return [found[name] for name in sorted(found)]


# ---------------------------------------------------------------- checking


def read_frontmatter(skill_md: Path) -> dict[str, Any]:
    """The YAML frontmatter of a ``SKILL.md`` as a dict."""
    text = skill_md.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        raise SkillError(f"{skill_md}: must start with a '---' frontmatter line")
    end = text.find("\n---", 4)
    if end < 0:
        raise SkillError(f"{skill_md}: the frontmatter has no closing '---' line")
    try:
        data = yaml.safe_load(text[4:end])
    except yaml.YAMLError as exc:
        raise SkillError(f"{skill_md}: invalid frontmatter YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise SkillError(f"{skill_md}: the frontmatter must be a mapping")
    return data


def _check_frontmatter(skill_dir: Path) -> list[str]:
    try:
        meta = read_frontmatter(skill_dir / SKILL_FILE)
    except SkillError as exc:
        return [str(exc)]
    problems = []
    name = meta.get("name")
    if not isinstance(name, str) or not name:
        problems.append("frontmatter: 'name' is missing")
    else:
        if name != skill_dir.name:
            problems.append(f"frontmatter: name {name!r} differs from the folder name {skill_dir.name!r}")
        if not _NAME_RE.match(name) or len(name) > _NAME_MAX:
            problems.append(
                f"frontmatter: name {name!r} must be lowercase words joined by '-', at most {_NAME_MAX} chars"
            )
    description = meta.get("description")
    if not isinstance(description, str) or not description.strip():
        problems.append("frontmatter: 'description' is missing")
    elif len(description) > _DESCRIPTION_MAX:
        problems.append(f"frontmatter: 'description' is {len(description)} chars, at most {_DESCRIPTION_MAX}")
    return problems


def _check_links(skill_dir: Path, md: Path) -> list[str]:
    problems = []
    text = _FENCE_RE.sub("", md.read_text(encoding="utf-8"))
    for target in _LINK_RE.findall(text):
        if re.match(r"^[a-z][a-z0-9+.-]*:", target) or target.startswith("#"):
            continue  # a URL, mailto: or an anchor
        rel = target.split("#", 1)[0]
        resolved = (md.parent / rel).resolve()
        if not resolved.is_relative_to(skill_dir.resolve()):
            problems.append(
                f"{md.name}: link {target!r} leaves the skill folder (the skill is copied alone; link a URL instead)"
            )
        elif not resolved.exists():
            problems.append(f"{md.name}: link {target!r} points to a missing file")
    return problems


def _check_import(module_name: str, names: Sequence[str]) -> list[str]:
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:
        return [f"cannot import {module_name!r}: {exc}"]
    problems = []
    for name in names:
        if name == "*" or hasattr(module, name):
            continue
        try:
            importlib.import_module(f"{module_name}.{name}")
        except Exception:
            problems.append(f"{module_name!r} has no {name!r}")
    return problems


def _is_tgzr(module_name: str | None) -> bool:
    return module_name is not None and (module_name == "tgzr" or module_name.startswith("tgzr."))


def _check_code(md: Path) -> list[str]:
    problems = []
    text = md.read_text(encoding="utf-8")
    for number, (info, body) in enumerate(_FENCE_RE.findall(text), start=1):
        words = info.split()
        if not words or words[0] not in ("python", "py") or "no-check" in words[1:]:
            continue
        where = f"{md.name}, code block {number}"
        try:
            tree = ast.parse(body)
        except SyntaxError as exc:
            problems.append(
                f"{where}: syntax error line {exc.lineno}: {exc.msg} (mark the block 'python no-check' if intended)"
            )
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 0 and _is_tgzr(node.module):
                assert node.module is not None
                problems += [f"{where}: {p}" for p in _check_import(node.module, [a.name for a in node.names])]
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if _is_tgzr(alias.name):
                        problems += [f"{where}: {p}" for p in _check_import(alias.name, [])]
    return problems


def check_skill(skill_dir: Path) -> list[str]:
    """Problems with one skill folder (empty when it is valid).

    Checks the frontmatter (Agent Skills rules), that relative links stay
    inside the skill folder and exist, and that every ``tgzr`` import in the
    ``python`` code blocks resolves against the installed code. A block whose
    info string is ``python no-check`` is skipped.
    """
    skill_dir = Path(skill_dir)
    if not (skill_dir / SKILL_FILE).is_file():
        return [f"{skill_dir}: no {SKILL_FILE}"]
    problems = _check_frontmatter(skill_dir)
    for md in sorted(skill_dir.rglob("*.md")):
        problems += _check_links(skill_dir, md)
        problems += _check_code(md)
    return problems


def check_distribution(distribution: str) -> dict[str, list[str]]:
    """``{skill name: problems}`` for every skill ``distribution`` ships, only
    the skills with problems. Raises :class:`SkillError` when it ships none.

    For the owner package's tests::

        def test_agent_skills():
            assert check_distribution("tgzr.edge.nice_client") == {}
    """
    sources = discover([distribution])
    if not sources:
        raise SkillError(f"{distribution} ships no skill under the {ENTRY_POINT_GROUP!r} entry-point group")
    report = {s.name: check_skill(s.path) for s in sources}
    return {name: problems for name, problems in report.items() if problems}


# ---------------------------------------------------------------- syncing


def _tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if path.is_dir() or "__pycache__" in rel.parts or path.suffix == ".pyc" or path.name == "__init__.py":
            continue
        digest.update(rel.as_posix().encode() + b"\0")
        digest.update(path.read_bytes() + b"\0")
    return digest.hexdigest()


def _read_manifest(target: Path) -> dict[str, dict[str, str]]:
    path = target / MANIFEST_NAME
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        skills = data["skills"]
        if not isinstance(skills, dict):
            raise TypeError("'skills' is not a mapping")
        return skills
    except (ValueError, KeyError, TypeError) as exc:
        raise SkillError(
            f"{path}: unreadable manifest ({exc}); delete it and the skills it lists, then sync again"
        ) from exc


def _write_manifest(target: Path, skills: dict[str, dict[str, str]]) -> None:
    data = {
        "format": MANIFEST_FORMAT,
        "written_by": "tgzr.tools.devops",
        "note": "The skills listed here are copies from installed packages; edit them in their package, "
        "then run `tgzr.tools.devops skills sync`.",
        "skills": dict(sorted(skills.items())),
    }
    (target / MANIFEST_NAME).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _plan_target(
    target: Path, sources: Sequence[SkillSource], manifest: dict[str, dict[str, str]], force: bool, prune: bool
) -> list[str]:
    """Raise before anything is written if this target cannot be synced."""
    for source in sources:
        dest = target / source.name
        if not dest.exists():
            continue
        if source.name not in manifest:
            raise SkillConflict(
                f"{dest} exists but was not written by tgzr.tools.devops: rename or remove it, then sync again"
            )
        if not force and _tree_digest(dest) != manifest[source.name].get("digest"):
            raise SkillConflict(
                f"{dest} was edited after the last sync; edit the skill in {manifest[source.name].get('distribution')} "
                "instead, or sync with --force to overwrite it"
            )
    names = {s.name for s in sources}
    return [name for name in manifest if name not in names] if prune else []


def sync(
    sources: Sequence[SkillSource], targets: Sequence[Path], *, force: bool = False, prune: bool = True
) -> SyncReport:
    """Copy ``sources`` into every target folder (created if missing).

    Skills listed in a target's manifest but not in ``sources`` are removed
    when ``prune`` (their package is gone). Every target is checked before any
    is written: a folder the manifest does not list, or a synced skill edited
    by hand (unless ``force``), raises :class:`SkillConflict`.
    """
    report = SyncReport()
    plans = []
    for target in targets:
        target = Path(target).expanduser().resolve()
        manifest = _read_manifest(target)
        plans.append((target, manifest, _plan_target(target, sources, manifest, force, prune)))
    for target, manifest, to_remove in plans:
        target.mkdir(parents=True, exist_ok=True)
        added, updated, unchanged, removed = [], [], [], []
        for source in sources:
            dest = target / source.name
            digest = source.digest
            entry = {"distribution": source.distribution, "version": source.version, "digest": digest}
            known = manifest.get(source.name, {})
            # The content decides, not the version: in the tgzr.core monorepo every
            # commit changes the development version of every package.
            if dest.exists() and known.get("digest") == digest and _tree_digest(dest) == digest:
                unchanged.append(source.name)
                continue
            (updated if dest.exists() else added).append(source.name)
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(source.path, dest, ignore=_IGNORED)
            manifest[source.name] = entry
        for name in to_remove:
            shutil.rmtree(target / name, ignore_errors=True)
            del manifest[name]
            removed.append(name)
        _write_manifest(target, manifest)
        report.added[target], report.updated[target] = added, updated
        report.unchanged[target], report.removed[target] = unchanged, removed
    return report


def stale(sources: Sequence[SkillSource], targets: Sequence[Path]) -> list[str]:
    """What ``sync`` would change in ``targets``, without writing anything.

    Used by CI in the tgzr.core repository: the copies synced at the root must
    match the skills in the packages. Versions are ignored, contents are not.
    """
    problems: list[str] = []
    for target in targets:
        target = Path(target).expanduser().resolve()
        manifest = _read_manifest(target)
        names = {s.name for s in sources}
        for source in sources:
            dest = target / source.name
            if not dest.exists():
                problems.append(f"{dest}: missing (skill of {source.distribution})")
            elif _tree_digest(dest) != source.digest:
                problems.append(f"{dest}: differs from the skill in {source.distribution}")
            elif manifest.get(source.name, {}).get("digest") != source.digest:
                problems.append(f"{dest}: not recorded in {MANIFEST_NAME}")
        for name in manifest:
            if name not in names:
                problems.append(f"{target / name}: synced from a package that no longer ships it")
    return problems


def synced(target: Path) -> dict[str, dict[str, str]]:
    """The manifest of one target folder: ``{skill: {distribution, version, digest}}``."""
    return _read_manifest(Path(target).expanduser().resolve())

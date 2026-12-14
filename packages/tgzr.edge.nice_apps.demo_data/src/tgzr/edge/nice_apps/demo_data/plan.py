"""What the demo data app creates, planned without the org (pure, tested on its own).

- The **episodic project entity types**: ``project`` (under the org), ``episode`` (under a
  project), ``shot`` (under an episode); ``assets`` (under a project), ``asset_type`` (under
  assets), ``asset`` (under an asset type); ``task`` (under a shot or an asset: the ecosystem's
  one task type; apps tell shot tasks from asset tasks by the ancestors' types).
- Codes: episodes ``EP01``, ``EP02``...; shots ``SH010``, ``SH020``... (steps of 10). New ones
  continue after the highest existing code of their parent (``EP03`` then ``EP04``; ``SH030``
  then ``SH040``).
- Every created shot gets the tasks :data:`SHOT_TASKS`, every created asset :data:`ASSET_TASKS`.
- Assets: one ``assets`` entity per project (code ``assets``), the asset types and assets of
  :data:`ASSETS`; only the missing ones are planned.
- A plan is a flat list of :class:`Planned`, parents first: each names its parent by its index
  in the plan, by an existing entity's id, or ``None`` for the entity the plan is created under.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from tgzr.orgs.contract.builtins.entities import ORG_PARENT, DefineEntityType, EntityTypeRow, UpdateEntityType

__all__ = [
    "ASSETS",
    "ASSETS_CODE",
    "ASSET_TASKS",
    "EPISODIC_TYPES",
    "MAX_EPISODES",
    "MAX_SHOTS",
    "NEEDS",
    "PARENTS",
    "SHOT_STEP",
    "SHOT_TASKS",
    "ExistingAssets",
    "Planned",
    "episode_code",
    "extended_types",
    "missing_types",
    "next_number",
    "plan_assets",
    "plan_episodes",
    "plan_project",
    "plan_shots",
    "shot_code",
    "summary",
    "type_problems",
]

EPISODIC_TYPES: list[DefineEntityType] = [
    DefineEntityType(name="project", title="Project", icon="folder", allowed_parents=[ORG_PARENT]),
    DefineEntityType(name="episode", title="Episode", icon="movie", allowed_parents=["project"]),
    DefineEntityType(name="shot", title="Shot", icon="videocam", allowed_parents=["episode"]),
    DefineEntityType(name="assets", title="Assets", icon="inventory_2", allowed_parents=["project"]),
    DefineEntityType(name="asset_type", title="Asset type", icon="category", allowed_parents=["assets"]),
    DefineEntityType(name="asset", title="Asset", icon="view_in_ar", allowed_parents=["asset_type"]),
    DefineEntityType(name="task", title="Task", icon="task_alt", allowed_parents=["shot", "asset"]),
]
# The parents each type must accept for the demo tree (the org root is "org").
PARENTS: dict[str, list[str]] = {t.name: t.allowed_parents for t in EPISODIC_TYPES}
# The types each button of the Create Entities page creates.
NEEDS: dict[str, list[str]] = {
    "project": ["project", "episode", "shot", "task"],
    "episode": ["episode", "shot", "task"],
    "shot": ["shot", "task"],
    "assets": ["assets", "asset_type", "asset", "task"],
}

SHOT_STEP = 10
MAX_EPISODES = 100  # per dialog
MAX_SHOTS = 200  # per parent
SHOT_TASKS = ["anim", "render", "comp"]
ASSET_TASKS = ["modeling", "rig", "surf"]
ASSETS_CODE = "assets"
ASSETS: dict[str, list[str]] = {
    "chars": ["alice", "bob"],
    "sets": ["kitchen"],
    "props": ["table", "glass", "chair"],
    "bg": ["sunset"],
}


@dataclass(frozen=True)
class Planned:
    """One entity to create. ``parent``: the index of its parent in the plan, an existing
    entity's id, or ``None`` for the entity the plan is created under (the org root for a
    project)."""

    type: str
    code: str
    name: str = ""
    parent: int | str | None = None


@dataclass(frozen=True)
class ExistingAssets:
    """What a project already has: its ``assets`` entity, asset types (code -> id) and assets
    (``(asset type code, asset code)``)."""

    assets_id: str | None = None
    types: Mapping[str, str] | None = None
    assets: frozenset[tuple[str, str]] = frozenset()


def _add(items: list[Planned], item: Planned) -> int:
    items.append(item)
    return len(items) - 1


def episode_code(number: int) -> str:
    return f"EP{number:02d}"


def shot_code(number: int) -> str:
    return f"SH{number:03d}"


def next_number(codes: Iterable[str], prefix: str, step: int = 1) -> int:
    """The number after the highest ``<prefix><digits>`` code, on the step's grid (``SH015``
    then ``SH020``); ``step`` when there is none."""
    pattern = re.compile(rf"^{re.escape(prefix)}(\d+)$")
    numbers = [int(m.group(1)) for c in codes if (m := pattern.match(c))]
    if not numbers:
        return step
    return (max(numbers) // step + 1) * step


def _add_shots(items: list[Planned], count: int, first: int, parent: int | None) -> None:
    for i in range(count):
        shot = _add(items, Planned("shot", shot_code(first + i * SHOT_STEP), parent=parent))
        for task in SHOT_TASKS:
            _add(items, Planned("task", task, parent=shot))


def _add_episodes(items: list[Planned], count: int, shots_per_episode: int, first: int, parent: int | None) -> None:
    for i in range(count):
        number = first + i
        episode = _add(items, Planned("episode", episode_code(number), f"Episode {number}", parent))
        _add_shots(items, shots_per_episode, SHOT_STEP, episode)


def plan_shots(count: int, first: int = SHOT_STEP) -> list[Planned]:
    """``count`` shots from number ``first``, ``SHOT_STEP`` apart, each with its tasks."""
    items: list[Planned] = []
    _add_shots(items, count, first, None)
    return items


def plan_episodes(count: int, shots_per_episode: int, first: int = 1) -> list[Planned]:
    """``count`` episodes from number ``first``, each with its shots and their tasks."""
    items: list[Planned] = []
    _add_episodes(items, count, shots_per_episode, first, None)
    return items


def plan_project(code: str, name: str, episodes: int, shots_per_episode: int) -> list[Planned]:
    """A project under the org root, its episodes, their shots and the shots' tasks."""
    items = [Planned("project", code, name)]
    _add_episodes(items, episodes, shots_per_episode, 1, 0)
    return items


def plan_assets(existing: ExistingAssets = ExistingAssets()) -> list[Planned]:
    """The ``assets`` entity, asset types and assets of :data:`ASSETS` a project lacks (it is
    the plan's parent), each created asset with its tasks."""
    items: list[Planned] = []
    types = existing.types or {}
    container: int | str = existing.assets_id or _add(items, Planned("assets", ASSETS_CODE, "Assets"))
    for type_code, codes in ASSETS.items():
        asset_type: int | str | None = types.get(type_code)
        for code in codes:
            if (type_code, code) in existing.assets:
                continue
            if asset_type is None:
                asset_type = _add(items, Planned("asset_type", type_code, parent=container))
            asset = _add(items, Planned("asset", code, parent=asset_type))
            for task in ASSET_TASKS:
                _add(items, Planned("task", task, parent=asset))
    return items


def summary(plan: Sequence[Planned]) -> str:
    """``"1 project, 3 episodes, 30 shots, 90 tasks"``."""
    words = {
        "project": ("project", "projects"),
        "episode": ("episode", "episodes"),
        "shot": ("shot", "shots"),
        "assets": ("assets entity", "assets entities"),
        "asset_type": ("asset type", "asset types"),
        "asset": ("asset", "assets"),
        "task": ("task", "tasks"),
    }
    parts = []
    for kind, (one, many) in words.items():
        n = sum(1 for p in plan if p.type == kind)
        if n:
            parts.append(f"{n} {one if n == 1 else many}")
    return ", ".join(parts) or "nothing"


def type_problems(rows: Iterable[EntityTypeRow]) -> dict[str, str]:
    """Why each episodic type cannot be used yet, by type name (empty: all usable)."""
    by_name = {r.name: r for r in rows}
    problems: dict[str, str] = {}
    for spec in EPISODIC_TYPES:
        row = by_name.get(spec.name)
        if row is None:
            problems[spec.name] = f"{spec.name}: not defined"
        elif lacking := _lacking(spec, row):
            allowed = ", ".join(row.allowed_parents)
            problems[spec.name] = f"{spec.name}: not allowed under {', '.join(lacking)} (allowed under: {allowed})"
    return problems


def _lacking(spec: DefineEntityType, row: EntityTypeRow) -> list[str]:
    return [p for p in spec.allowed_parents if p not in row.allowed_parents]


def missing_types(rows: Iterable[EntityTypeRow]) -> list[DefineEntityType]:
    """The episodic types the org does not define."""
    names = {r.name for r in rows}
    return [spec for spec in EPISODIC_TYPES if spec.name not in names]


def extended_types(rows: Iterable[EntityTypeRow]) -> list[tuple[str, UpdateEntityType]]:
    """The defined episodic types that lack parents of the demo tree, by type id, each with
    the update adding them (its other parents, title, icon, attributes and code pattern
    kept): ``task`` from the ``minimal`` template, under ``project``, gets ``shot`` and
    ``asset``."""
    by_name = {r.name: r for r in rows}
    updates: list[tuple[str, UpdateEntityType]] = []
    for spec in EPISODIC_TYPES:
        row = by_name.get(spec.name)
        if row is None or not (lacking := _lacking(spec, row)):
            continue
        update = UpdateEntityType(
            title=row.title,
            icon=row.icon,
            allowed_parents=[*row.allowed_parents, *lacking],
            attributes_schema=row.attributes_schema,
            code_pattern=row.code_pattern,
        )
        updates.append((row.id, update))
    return updates

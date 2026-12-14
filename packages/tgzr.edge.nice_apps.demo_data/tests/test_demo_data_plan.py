"""The demo data plans: codes, the tree, the types' problems (no org)."""

from __future__ import annotations

from tgzr.edge.nice_apps.demo_data import plan
from tgzr.orgs.contract.builtins.entities import EntityTypeRow


def row(name: str, *parents: str) -> EntityTypeRow:
    return EntityTypeRow(
        id=name, name=name, title=name, icon="", allowed_parents=list(parents), attributes_schema={}, code_pattern=None
    )


def test_codes_continue_after_the_highest():
    assert plan.next_number([], "EP") == 1
    assert plan.next_number(["EP01", "EP03", "intro", "EPX"], "EP") == 4
    assert plan.next_number([], "SH", 10) == 10
    assert plan.next_number(["SH010", "SH030"], "SH", 10) == 40
    assert plan.next_number(["SH015"], "SH", 10) == 20  # back on the grid
    assert plan.episode_code(4) == "EP04" and plan.episode_code(123) == "EP123"
    assert plan.shot_code(40) == "SH040"


def test_a_project_plan_names_parents_by_index():
    items = plan.plan_project("DEMO", "Demo", episodes=2, shots_per_episode=1)
    assert [(p.type, p.code, p.parent) for p in items] == [
        ("project", "DEMO", None),
        ("episode", "EP01", 0),
        ("shot", "SH010", 1),
        ("task", "anim", 2),
        ("task", "render", 2),
        ("task", "comp", 2),
        ("episode", "EP02", 0),
        ("shot", "SH010", 6),
        ("task", "anim", 7),
        ("task", "render", 7),
        ("task", "comp", 7),
    ]
    assert items[0].name == "Demo" and items[1].name == "Episode 1"
    assert plan.summary(items) == "1 project, 2 episodes, 2 shots, 6 tasks"


def test_episodes_and_shots_under_the_current_entity():
    items = plan.plan_episodes(2, 1, first=3)
    assert [(p.code, p.parent) for p in items if p.type != "task"] == [
        ("EP03", None),
        ("SH010", 0),
        ("EP04", None),
        ("SH010", 5),
    ]
    shots = plan.plan_shots(2, first=40)
    assert [(p.code, p.parent) for p in shots if p.type == "shot"] == [("SH040", None), ("SH050", None)]
    assert plan.summary(plan.plan_shots(1)) == "1 shot, 3 tasks"
    assert plan.summary([]) == "nothing"


def test_assets_plan_only_what_is_missing():
    items = plan.plan_assets()
    assert items[0] == plan.Planned("assets", "assets", "Assets", None)
    assert plan.summary(items) == "1 assets entity, 4 asset types, 7 assets, 21 tasks"
    chars = items.index(plan.Planned("asset_type", "chars", parent=0))
    alice = items.index(plan.Planned("asset", "alice", parent=chars))
    assert [p.code for p in items if p.parent == alice] == ["modeling", "rig", "surf"]

    # an existing assets entity, chars with alice: only bob under chars, the other types new
    existing = plan.ExistingAssets(assets_id="A", types={"chars": "C"}, assets=frozenset({("chars", "alice")}))
    items = plan.plan_assets(existing)
    assert [(p.type, p.code, p.parent) for p in items if p.type != "task"][:3] == [
        ("asset", "bob", "C"),
        ("asset_type", "sets", "A"),
        ("asset", "kitchen", 4),
    ]
    assert plan.summary(items) == "3 asset types, 6 assets, 18 tasks"

    everything = frozenset((t, a) for t, codes in plan.ASSETS.items() for a in codes)
    types = {t: t.upper() for t in plan.ASSETS}
    assert plan.plan_assets(plan.ExistingAssets(assets_id="A", types=types, assets=everything)) == []


def test_type_problems_and_missing_types():
    minimal = [row("project", "org"), row("task", "project")]
    others = [t.name for t in plan.EPISODIC_TYPES if t.name not in ("project", "task")]
    assert plan.type_problems(minimal) == {
        **{name: f"{name}: not defined" for name in others},
        "task": "task: not allowed under shot, asset (allowed under: project)",
    }
    assert [t.name for t in plan.missing_types(minimal)] == others
    [(type_id, update)] = plan.extended_types(minimal)
    assert type_id == "task" and update.allowed_parents == ["project", "shot", "asset"]
    assert update.title == "task"  # the row's, kept

    defined = [row(t.name, *t.allowed_parents) for t in plan.EPISODIC_TYPES]
    assert plan.type_problems(defined) == {} and plan.missing_types(defined) == []
    assert plan.extended_types(defined) == []
    elsewhere = [r if r.name != "shot" else row("shot", "sequence") for r in defined]
    assert plan.type_problems(elsewhere) == {"shot": "shot: not allowed under episode (allowed under: sequence)"}
    assert plan.missing_types(elsewhere) == []
    assert plan.type_problems([*defined[:2], row("shot", "episode", "x"), *defined[3:]]) == {}

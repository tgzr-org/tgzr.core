"""Built-in environments module (M4 acceptance: the fold and resolution).

The resolver is replaced by a fake except in the ``slow`` tests at the end,
which call ``uv pip compile`` against PyPI.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from org_conftest import ISSUER, bearer, member_token
from tgzr.libs.package_management import LockFile, ResolutionError, Target, compile_lock, lock_hash
from tgzr.orgs.contract.builtins.environments import EnvSpec, ReqOp
from tgzr.orgs.org.api.app import create_app
from tgzr.orgs.org.auth import Forbidden, Principal, system_principal
from tgzr.orgs.org.builtin.environments import Level, fold
from tgzr.orgs.org.modules import CommandRejected, EnvContext, Module
from tgzr.orgs.org.org import Org

A = system_principal("test")
LINUX = {"python_version": "3.12", "python_platform": "x86_64-unknown-linux-gnu"}
WINDOWS = {"python_version": "3.12", "python_platform": "x86_64-pc-windows-msvc"}
PYPI = "https://pypi.org/simple"


class FakeResolver:
    """Pins every requirement at 1.0 (or its == version); 'conflict' in a requirement fails."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.generation = 0  # bump to simulate new versions on the index

    def __call__(self, requirements, target, *, indexes=(), constraints=(), provided=None, spec_hash="", timeout=None):
        self.calls.append(
            {
                "requirements": list(requirements),
                "target": target,
                "indexes": list(indexes),
                "constraints": list(constraints),
                "provided": dict(provided or {}),
            }
        )
        if any("conflict" in r for r in requirements):
            raise ResolutionError("Because conflict>=2 and conflict<2, the requirements are unsatisfiable.")
        lines = [f"# target: {target.python_version} {target.python_platform}"]
        for r in requirements:
            name = r.split("=")[0].split("<")[0].split(">")[0].split("[")[0]
            lines.append(f"{name}==1.{self.generation} --hash=sha256:00")
        text = "\n".join(lines) + "\n"
        return LockFile(text=text, lock_hash=lock_hash(text), target=target, pins={})


def pipeline_reqs(ctx: EnvContext) -> list[str]:
    out = ["studio-core>=1"]
    if ctx.profile.startswith("dcc:"):
        out.append(f"dcc-bridge-{ctx.dcc_name}")
    return out


pipeline = Module("pipeline", "1.0.0", publisher="platform", environment_requirements=pipeline_reqs)


@pytest.fixture
def env_org(org_settings, issuer, first_party_modules):
    n = Org(org_settings, modules=[*first_party_modules, pipeline], jwks_fetch=issuer.jwks)
    n.migrate()
    n.seed_entity_types()
    n.seed_access()
    n.environments.resolver = FakeResolver()
    x = n.commands.execute
    x(A, "entities.EntityType", "define", {"name": "episode", "title": "Episode", "allowed_parents": ["project"]})
    x(A, "entities.EntityType", "define", {"name": "shot", "title": "Shot", "allowed_parents": ["episode"]})
    from tgzr.orgs.org.builtin.entities import type_id

    x(A, "entities.EntityType", "update", {"title": "Task", "allowed_parents": ["project", "shot"]}, type_id("task"))
    n.catch_up()
    yield n
    n.close()


def create(org, type_, code, parent=None) -> str:
    return org.commands.execute(
        A, "entities.Entity", "create", {"type": type_, "code": code, "parent_id": parent}
    ).aggregate_id


def set_spec(org, entity_id, spec: dict, profile="python", who=A):
    return org.commands.execute(
        who, "environments.Spec", "set", {"entity_id": entity_id, "profile": profile, "spec": spec}
    )


def ops(*pairs) -> list[dict]:
    return [{"op": o, "requirement": r} for o, r in pairs]


def ctx(org, entity_id, target=LINUX, who=A, **kw):
    org.catch_up()
    return org.queries.run(who, "environments", "context", {"entity_id": entity_id, "target": target, **kw})


@pytest.fixture
def tree(env_org):
    """project P > episode E03 > shot SH010 > task T42, with the spec's example."""
    org = env_org
    p = create(org, "project", "P")
    e = create(org, "episode", "E03", p)
    s = create(org, "shot", "SH010", e)
    t = create(org, "task", "T42", s)
    set_spec(org, None, {"env": {"STUDIO": "acme", "DEBUG": "1"}, "interpreter": "3.11"})
    set_spec(org, p, {"ops": ops(("add", "studio-pipeline>=2,<3"), ("add", "numpy")), "env": {"PROJ": "P"}})
    set_spec(org, e, {"ops": ops(("override", "studio-pipeline==2.4.1")), "interpreter": "3.12"})
    set_spec(org, s, {"ops": ops(("add", "fx-tools>=1"), ("constrain", "fx-tools<3"), ("constrain", "attrs<24"))})
    set_spec(org, t, {"ops": ops(("remove", "numpy"), ("remove", "studio-core")), "env": {"DEBUG": None}})
    return org, {"p": p, "e": e, "s": s, "t": t}


# -- the fold ---------------------------------------------------------------------------


def test_fold_across_four_levels_with_module_contributions(tree):
    org, ids = tree
    r = ctx(org, ids["t"])
    # The spec's example; the module's studio-core was removed by the task.
    assert r.requirements == ["fx-tools<3,>=1", "studio-pipeline==2.4.1"]
    assert r.constraints == ["attrs<24"]  # constrain never adds a package
    assert r.interpreter == "3.12"  # the closest level wins
    assert r.target.python_version == "3.12"  # python profile: the interpreter is resolved for
    assert r.env == {"PROJ": "P", "STUDIO": "acme"} and r.unset == ["DEBUG"]
    assert r.indexes == list(dict.fromkeys(org.settings.trusted_publishers.values()))

    # The shot still has numpy and the module's requirement.
    assert ctx(org, ids["s"]).requirements == ["fx-tools<3,>=1", "numpy", "studio-core>=1", "studio-pipeline==2.4.1"]
    # The org root alone: the module contribution only.
    assert ctx(org, None).requirements == ["studio-core>=1"]


def test_explain_names_every_contributor(tree):
    org, ids = tree
    r = ctx(org, ids["t"])
    by = {e.package: e for e in r.explain}
    steps = lambda name: [(s.level, s.op, s.effect) for s in by[name].steps]  # noqa: E731
    assert steps("studio-pipeline") == [
        (f"entity:{ids['p']}", "add", "added"),
        (f"entity:{ids['e']}", "override", "replaced"),
    ]
    assert steps("numpy") == [(f"entity:{ids['p']}", "add", "added"), (f"entity:{ids['t']}", "remove", "removed")]
    assert steps("studio-core") == [("module:pipeline", "add", "added"), (f"entity:{ids['t']}", "remove", "removed")]
    assert by["studio-core"].requirement is None
    assert steps("fx-tools") == [
        (f"entity:{ids['s']}", "add", "added"),
        (f"entity:{ids['s']}", "constrain", "constrained"),
    ]
    assert by["attrs"].constraint == "attrs<24" and by["attrs"].requirement is None
    assert by["studio-pipeline"].steps[0].label == "project P"


def test_add_intersects_and_unites_extras():
    t = Target("3.12", "x86_64-unknown-linux-gnu")
    levels = [
        Level("org", "org", EnvSpec(ops=[ReqOp(op="add", requirement="pkg[a]>=1")])),
        Level("entity:x", "x", EnvSpec(ops=[ReqOp(op="add", requirement="PKG[b]<3")])),
        Level("entity:y", "y", EnvSpec(ops=[ReqOp(op="add", requirement="winonly; sys_platform == 'win32'")])),
    ]
    eff = fold(levels, t, trusted_indexes=["https://i"])
    assert eff.requirement_list() == ["pkg[a,b]<3,>=1"]
    assert [s.effect for s in eff.explain["winonly"]] == ["ignored"]
    # A constraint set before the package is added applies when it is.
    eff = fold(
        [
            Level("org", "org", EnvSpec(ops=[ReqOp(op="constrain", requirement="pkg<2")])),
            Level(
                "entity:x",
                "x",
                EnvSpec(ops=[ReqOp(op="add", requirement="pkg")]),
            ),
        ],
        t,
        trusted_indexes=[],
    )
    assert eff.requirement_list() == ["pkg<2"] and eff.constraint_list() == []


def test_equal_effective_specs_share_a_spec_hash(tree):
    org, ids = tree
    other = create(org, "task", "T43", ids["s"])
    set_spec(org, other, {"ops": ops(("remove", "studio-core"), ("remove", "numpy")), "env": {"DEBUG": None}})
    a, b = ctx(org, ids["t"]), ctx(org, other)
    assert a.spec_hash == b.spec_hash and a.lock_hash == b.lock_hash
    assert ctx(org, ids["s"]).spec_hash != a.spec_hash
    # The target is part of the spec hash.
    assert ctx(org, ids["t"], WINDOWS).spec_hash != a.spec_hash


def test_dcc_profile_gets_module_context_and_provided(tree):
    org, ids = tree
    set_spec(
        org, ids["p"], {"ops": ops(("add", "numpy"), ("add", "bpy-tools")), "interpreter": "~=5.3.0"}, "dcc:blender"
    )
    r = ctx(
        org,
        ids["s"],
        {"python_version": "3.11", "python_platform": "x86_64-pc-windows-msvc"},
        profile="dcc:blender",
        dcc_version="5.3.0",
        provided={"numpy": "1.26.4"},
    )
    assert r.target.python_version == "3.11"  # a DCC's interpreter is the caller's
    assert "dcc-bridge-blender" in r.requirements
    call = org.environments.resolver.calls[-1]
    assert call["provided"] == {"numpy": "1.26.4"}


def test_spec_validation(env_org):
    org = env_org
    p = create(org, "project", "P")
    with pytest.raises(CommandRejected, match="trusted index"):
        set_spec(org, p, {"indexes": ["https://evil.example/simple"]})
    with pytest.raises(CommandRejected, match="unknown entity"):
        set_spec(org, "0" * 36, {})
    with pytest.raises(Exception, match="bare package name"):
        set_spec(org, p, {"ops": ops(("remove", "numpy>=1"))})
    with pytest.raises(Exception, match="URL requirement"):
        set_spec(org, p, {"ops": ops(("add", "x @ https://example.com/x.whl"))})
    with pytest.raises(CommandRejected, match="no python spec"):
        org.commands.execute(A, "environments.Spec", "clear", {"entity_id": p, "profile": "python"})
    set_spec(org, p, {"ops": ops(("add", "numpy"))})
    org.commands.execute(A, "environments.Spec", "clear", {"entity_id": p, "profile": "python"})
    org.catch_up()
    assert org.queries.run(A, "environments", "specs", {"entity_id": p}) == []


# -- permissions --------------------------------------------------------------------------


def user(sub: str) -> Principal:
    return Principal(issuer=ISSUER, subject=sub, app="test", permissions=frozenset())


def test_write_needs_manager_read_needs_viewer(tree):
    org, ids = tree
    grant = lambda obj, rel, sub: org.commands.execute(  # noqa: E731
        A, "access.Tuple", "grant", {"object": obj, "relation": rel, "subject": f"user:{ISSUER}|{sub}"}
    )
    grant(f"entity:{ids['e']}", "manager", "carol")
    grant(f"entity:{ids['p']}", "viewer", "bob")
    org.catch_up()
    carol, bob = user("carol"), user("bob")
    set_spec(org, ids["s"], {"ops": ops(("add", "x"))}, who=carol)  # inherited from the episode
    with pytest.raises(Forbidden):
        set_spec(org, ids["p"], {}, who=carol)
    with pytest.raises(Forbidden):
        set_spec(org, None, {}, who=carol)  # the org root: org admins
    with pytest.raises(Forbidden):
        set_spec(org, ids["t"], {}, who=bob)
    assert ctx(org, ids["t"], who=bob).spec_hash
    with pytest.raises(Forbidden):
        org.commands.execute(
            carol,
            "environments.Lock",
            "record_resolved",
            {"spec_hash": "x", "target": "t", "lock_hash": "h", "text": ""},
        )
    with pytest.raises(Forbidden):
        ctx(org, ids["t"], who=user("nobody"))


# -- resolution ---------------------------------------------------------------------------


def test_locks_are_sticky_until_spec_change_or_refresh(tree):
    org, ids = tree
    resolver = org.environments.resolver
    first = ctx(org, ids["t"])
    assert first.lock_hash and first.lock_url == f"/locks/{first.lock_hash}"
    calls = len(resolver.calls)
    resolver.generation = 1  # new versions on the index
    assert ctx(org, ids["t"]).lock_hash == first.lock_hash
    assert len(resolver.calls) == calls  # served from the store

    # A refresh of an ancestor's subtree resolves again: new versions.
    org.commands.execute(A, "environments.Lock", "refresh", {"entity_id": ids["e"], "profile": "python"})
    org.catch_up()
    refreshed = ctx(org, ids["t"])
    assert refreshed.lock_hash != first.lock_hash
    assert refreshed.spec_hash == first.spec_hash
    # The old lock stays in the store.
    assert org.environments.lock_text(first.lock_hash)

    # A spec change gives a new spec hash, resolved ahead of time for the known targets.
    set_spec(org, ids["t"], {"ops": ops(("remove", "numpy"))})
    org.catch_up()
    known = {(c["target"].python_platform, tuple(c["requirements"])) for c in resolver.calls[calls:]}
    assert ("x86_64-pc-windows-msvc", ("fx-tools<3,>=1", "studio-core>=1", "studio-pipeline==2.4.1")) in known
    n = len(resolver.calls)
    changed = ctx(org, ids["t"])  # Linux was resolved ahead of time
    assert changed.spec_hash != first.spec_hash and changed.lock_hash
    assert len(resolver.calls) == n


def test_move_resolves_ahead(tree):
    org, ids = tree
    other = create(org, "project", "Q")
    org.catch_up()
    resolver = org.environments.resolver
    n = len(resolver.calls)
    org.commands.execute(A, "entities.Entity", "move", {"parent_id": other}, ids["t"])  # tasks may sit on projects
    org.catch_up()
    reqs = {tuple(c["requirements"]) for c in resolver.calls[n:]}
    assert ("fx-tools<3,>=1", "studio-pipeline==2.4.1") not in reqs  # under Q: no shot/episode specs
    r = ctx(org, ids["t"])
    assert r.requirements == [] and r.interpreter == "3.11"


def test_conflict_gives_lock_failed(tree):
    org, ids = tree
    set_spec(org, ids["t"], {"ops": ops(("add", "conflict>=2"))})
    r = ctx(org, ids["t"])
    assert r.lock_hash is None and "unsatisfiable" in (r.error or "")
    failed = [e for e in org.store.read(after=0, limit=1000) if e.event_type == "environments.Lock.Failed"]
    assert failed and "unsatisfiable" in failed[-1].data["error"]


def test_get_lock_over_http(tree, issuer):
    org, ids = tree
    r = ctx(org, ids["t"])
    org.catch_up()
    with TestClient(create_app(org)) as c:
        assert c.get(r.lock_url).status_code == 401
        h = bearer(member_token(org, issuer, "nobody"))  # any authenticated principal
        got = c.get(r.lock_url, headers=h)
        assert got.status_code == 200 and "studio-pipeline==" in got.text
        assert c.get("/locks/" + "0" * 64, headers=h).status_code == 404
        # The context query through the envelope.
        admin = bearer(member_token(org, issuer, "alice", "admin"))
        body = c.post(
            "/queries",
            json={"query": "environments.context", "params": {"entity_id": ids["t"], "target": LINUX}},
            headers=admin,
        )
        assert body.status_code == 200, body.text
        assert body.json()["result"]["lock_hash"] == r.lock_hash


# -- real uv against PyPI (slow) --------------------------------------------------------------


@pytest.mark.slow
@pytest.mark.network
def test_compile_lock_for_windows_and_linux_with_provided():
    for platform in ("x86_64-pc-windows-msvc", "x86_64-unknown-linux-gnu"):
        lock = compile_lock(
            ["requests<3", "numpy"],
            Target("3.11", platform),
            indexes=[PYPI],
            provided={"numpy": "1.26.4"},
            spec_hash="s",
        )
        assert f"# target: 3.11 {platform}" in lock.text
        assert "requests==" in lock.text and "--hash=sha256:" in lock.text
        assert "# provided: numpy==1.26.4" in lock.text
        assert "\nnumpy==" not in lock.text and "numpy" not in lock.pins  # provided: constrained, absent
        assert lock.lock_hash == lock_hash(lock.text)
    # numpy pinned at the provided version constrains what requires it.
    with pytest.raises(ResolutionError):
        compile_lock(
            ["numpy>=2"], Target("3.11", "x86_64-unknown-linux-gnu"), indexes=[PYPI], provided={"numpy": "1.26.4"}
        )


@pytest.mark.slow
@pytest.mark.network
def test_real_conflict_records_uv_message(env_org):
    org = env_org
    org.environments.resolver = compile_lock
    org.settings.trusted_publishers = {"platform": PYPI}
    p = create(org, "project", "P")
    set_spec(org, p, {"ops": ops(("add", "requests>=2.30"), ("constrain", "requests<2.30"))})
    org.settings.env_targets = []
    r = ctx(org, p)
    assert r.lock_hash is None and r.error and "requests" in r.error

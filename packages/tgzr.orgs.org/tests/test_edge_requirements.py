"""Built-in edge_requirements module: home plugins derived from the installed
modules' callables, resolved per platform (D48)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from org_conftest import add_member, bearer, member_token
from packaging.requirements import Requirement
from packaging.version import Version
from pydantic import ValidationError
from tgzr.libs.package_management import LockFile, ResolutionError, Target, lock_hash
from tgzr.orgs.org.api.app import create_app
from tgzr.orgs.org.auth import AUTHENTICATED
from tgzr.orgs.org.builtin.edge_requirements import EdgeQuery, EdgeRequirementsService
from tgzr.orgs.org.modules import EdgeInfo, Module, NoPayload, QueryCtx
from tgzr.orgs.org.modules.api import ModuleDefinitionError
from tgzr.orgs.org.modules.loader import ModuleLoadError, check_module
from tgzr.orgs.org.org import Org
from tgzr.orgs.org.settings import OrgSettings

LINUX = Target("3.12", "x86_64-unknown-linux-gnu")
WINDOWS = Target("3.12", "x86_64-pc-windows-msvc")
INDEX = "https://pkgs.example/simple"
PARAMS = {"client": "tgzr.edge.home==1.2.0", "python_version": "3.12", "python_platform": "x86_64-unknown-linux-gnu"}


def edge(target: Target = LINUX, groups=("staff",), client: str = "tgzr.edge.home==1.2.0") -> EdgeInfo:
    return EdgeInfo(Requirement(client), target, frozenset(groups), frozenset({"member"}))


class FakeResolver:
    def __init__(self, pins: dict[str, str] | None = None, error: str | None = None):
        self.pins = pins or {}
        self.error = error
        self.calls: list[tuple[list[str], Target, list[str]]] = []

    def __call__(self, requirements, target, *, indexes=()):
        self.calls.append(([str(r) for r in requirements], target, list(indexes)))
        if self.error:
            raise ResolutionError(self.error)
        text = "".join(f"{k}=={v} --hash=sha256:00\n" for k, v in sorted(self.pins.items()))
        return LockFile(text=text, lock_hash=lock_hash(text), target=target, pins=dict(self.pins))


def _registry(**fns) -> SimpleNamespace:
    return SimpleNamespace(
        modules={ns: SimpleNamespace(module=SimpleNamespace(edge_requirements=fn)) for ns, fn in fns.items()}
    )


def _settings() -> OrgSettings:
    return OrgSettings(_env_file=None, trusted_publishers={"platform": INDEX, "acme": INDEX, "b": "https://b/simple"})  # type: ignore[call-arg]


def notes_plugins(e: EdgeInfo) -> list:
    out = ["acme.plugin>=1.0", "win-helper; sys_platform == 'win32'"]
    if e.client_version >= Version("1.2"):
        out.append(Requirement("acme-new-ui"))
    if "editors" in e.groups:
        out.append("acme-editor")
    return out


def test_merged_resolved_per_platform_and_role():
    resolver = FakeResolver(
        {
            "acme-plugin": "1.4.0",
            "acme-new-ui": "0.3.0",
            "acme-editor": "2.0.0",
            "win-helper": "1.0.0",
            "some-dependency": "9.9",
        }
    )
    svc = EdgeRequirementsService(
        _settings(),
        _registry(notes=notes_plugins, tasks=lambda e: ["Acme_Plugin<2"], none=None),  # type: ignore[arg-type]
        resolver=resolver,
    )
    r = svc.get(edge())
    assert [(p.name, p.requirement, p.version, p.declared_by) for p in r.plugins] == [
        ("acme-plugin", "acme-plugin<2,>=1.0", "1.4.0", ["notes", "tasks"]),
        ("acme-new-ui", "acme-new-ui", "0.3.0", ["notes"]),
    ]
    assert (r.conflicts, r.errors) == ([], [])
    assert r.indexes == [INDEX, "https://b/simple"]
    assert (r.client, r.python_platform, r.groups, r.relations) == (
        "tgzr.edge.home==1.2.0",
        LINUX.python_platform,
        ["staff"],
        ["member"],
    )
    # The lock holds the client itself and the plugins (V3-D22).
    assert resolver.calls[0] == (
        ["tgzr.edge.home==1.2.0", "acme-plugin<2,>=1.0", "acme-new-ui"],
        LINUX,
        [INDEX, "https://b/simple"],
    )
    assert r.lock_text and "acme-plugin==1.4.0" in r.lock_text
    assert r.lock_hash == lock_hash(r.lock_text)

    names = [p.name for p in svc.get(edge(WINDOWS, groups=("editors",), client="tgzr.edge.home==1.1")).plugins]
    assert names == ["acme-plugin", "win-helper", "acme-editor"]


def test_module_errors_do_not_hide_other_plugins():
    def boom(e):
        raise RuntimeError("index down")

    svc = EdgeRequirementsService(
        _settings(),
        _registry(
            a=boom,
            b=lambda e: "acme-plugin",  # a string, not a list
            c=lambda e: ["x @ https://example.com/x.whl"],
            d=lambda e: [42],
            e=lambda e: ["not a requirement!"],
            ok=lambda e: ["acme-plugin"],
        ),
        resolver=FakeResolver({"acme-plugin": "1.0.0"}),
    )
    r = svc.get(edge())
    assert [p.name for p in r.plugins] == ["acme-plugin"]
    assert [p.declared_by for p in r.plugins] == [["ok"]]
    errors = {e.module: e.message for e in r.errors}
    assert list(errors) == ["a", "b", "c", "d", "e"]
    assert errors["a"] == "RuntimeError: index down"
    assert "list of requirements" in errors["b"]
    assert "trusted indexes" in errors["c"]
    assert "int" in errors["d"]
    assert errors["e"].startswith("InvalidRequirement")


def test_conflict_names_packages_and_modules():
    message = "Because you require acme_plugin>=2 and acme-plugin<2, we can conclude that your requirements are unsatisfiable."
    svc = EdgeRequirementsService(
        _settings(),
        _registry(
            notes=lambda e: ["acme.plugin>=2", "other"], tasks=lambda e: ["acme-plugin<2"], extra=lambda e: ["other"]
        ),
        resolver=FakeResolver(error=message),
    )
    r = svc.get(edge())
    assert [(c.packages, c.modules, c.message) for c in r.conflicts] == [(["acme-plugin"], ["notes", "tasks"], message)]
    assert [p.version for p in r.plugins] == [None, None]
    assert (r.lock_hash, r.lock_text) == (None, None)

    # Nothing recognisable in uv's message: every declaring module is involved.
    svc.resolver = FakeResolver(error="network error")
    (c,) = svc.get(edge(), refresh=True).conflicts
    assert (c.packages, c.modules) == (["acme-plugin", "other"], ["notes", "tasks", "extra"])


def test_cache_and_recent():
    resolver = FakeResolver({"p": "1"})
    svc = EdgeRequirementsService(_settings(), _registry(m=lambda e: ["p"]), resolver=resolver, keep=2)
    first = svc.get(edge())
    assert svc.get(edge()) is first
    assert len(resolver.calls) == 1
    svc.get(edge(), refresh=True)
    assert len(resolver.calls) == 2
    svc.get(edge(groups=("admins",)))
    svc.get(edge(WINDOWS))
    assert len(resolver.calls) == 4
    assert [(r.python_platform, r.groups) for r in svc.recent()] == [
        (WINDOWS.python_platform, ["staff"]),
        (LINUX.python_platform, ["admins"]),
    ]  # keep=2

    svc.ttl = 0
    svc.get(edge(WINDOWS))
    assert len(resolver.calls) == 5


def test_no_plugins_still_resolves_the_client_alone():
    resolver = FakeResolver()
    r = EdgeRequirementsService(_settings(), _registry(m=lambda e: []), resolver=resolver).get(edge())
    assert (r.plugins, r.conflicts, r.errors) == ([], [], [])
    assert [c[0] for c in resolver.calls] == [["tgzr.edge.home==1.2.0"]] and r.lock_hash is not None


@pytest.mark.parametrize(
    "override",
    [
        {"client": "tgzr.edge.home"},
        {"client": "tgzr.edge.home>=1.2"},
        {"client": "tgzr.edge.home==1.*"},
        {"client": "tgzr.edge.home[x]==1.2"},
        {"client": "tgzr.edge.home==1.2; os_name == 'nt'"},
        {"python_version": "3"},
        {"python_platform": "linux"},
        {"python_platform": "x86_64-unknown-plan9"},
    ],
)
def test_query_validation(override):
    with pytest.raises(ValidationError):
        EdgeQuery(**(PARAMS | override))


def test_query_normalizes_client():
    assert EdgeQuery(**(PARAMS | {"client": "tgzr.edge.home == 1.2.0"})).client == "tgzr.edge.home==1.2.0"


# -- module declarations ------------------------------------------------------------


def test_module_declaration_checks(org_settings):
    with pytest.raises(ModuleDefinitionError, match="must be a callable"):
        Module("acme", "1.0.0", publisher="platform", edge_requirements=["acme-plugin"])  # type: ignore[arg-type]
    with pytest.raises(ModuleLoadError, match="reserved"):
        check_module(Module("edge_requirements", "1.0.0", publisher="platform"), org_settings)

    open_module = Module("acme", "1.0.0", publisher="platform")

    @open_module.query("everything", permission=AUTHENTICATED)
    def everything(ctx: QueryCtx, params: NoPayload) -> list:
        return []

    assert open_module.used_permissions() == set()
    with pytest.raises(ModuleLoadError, match="only built-in modules"):
        check_module(open_module, org_settings)


# -- through the HTTP API -----------------------------------------------------------


@pytest.fixture
def plugin_org(org_settings, issuer, first_party_modules):
    acme = Module("acme", "1.0.0", publisher="platform", edge_requirements=notes_plugins)
    n = Org(org_settings, modules=[*first_party_modules, acme], jwks_fetch=issuer.jwks)
    n.migrate()
    add_member(n, "alice", "admin")
    n.edge_requirements.resolver = FakeResolver({"acme-plugin": "1.4.0", "acme-new-ui": "0.3.0"})
    yield n
    n.close()


def test_query_over_http(plugin_org, issuer):
    with TestClient(create_app(plugin_org)) as c:
        path = "/queries/edge_requirements/edge_requirements"
        assert c.get(path, params=PARAMS).status_code == 401
        nobody = bearer(member_token(plugin_org, issuer, "nobody"))  # any member, in no group
        r = c.get(path, params=PARAMS, headers=nobody)
        assert r.status_code == 200, r.text
        body = r.json()
        assert [(p["name"], p["version"]) for p in body["plugins"]] == [
            ("acme-plugin", "1.4.0"),
            ("acme-new-ui", "0.3.0"),
        ]
        assert (body["groups"], body["relations"]) == ([], ["member"])
        assert c.get(path, params=PARAMS | {"python_platform": "linux"}, headers=nobody).status_code == 422
        assert c.get(path, params=PARAMS | {"client": "tgzr.edge.home"}, headers=nobody).status_code == 422

        mods = {m["namespace"]: m for m in c.get("/modules", headers=nobody).json()}
        assert mods["acme"]["edge_requirements"] is True
        assert mods["tasks"]["edge_requirements"] is False
        (q,) = mods["edge_requirements"]["queries"]
        assert (q["permission"], q["allowed"]) == (AUTHENTICATED, True)


def test_an_org_without_home_plugins_still_gives_the_clients_lock():
    """The lock holds the client itself: an org whose modules declare no home plugin
    answers with it too (the desktop builds the org client's UI environment from it)."""
    resolver = FakeResolver(pins={"tgzr-edge-home": "1.2.0"})
    svc = EdgeRequirementsService(_settings(), _registry(notes=None), resolver=resolver)
    r = svc.get(edge())
    assert r.plugins == [] and r.conflicts == []
    assert r.lock_hash is not None and "tgzr-edge-home==1.2.0" in (r.lock_text or "")
    assert resolver.calls[0][0] == ["tgzr.edge.home==1.2.0"]

"""The hub as the client loads it, with a fake installer and a fake catalog."""

from __future__ import annotations

import asyncio
import time
from importlib.metadata import EntryPoint, entry_points
from pathlib import Path

import pytest
from nc_live import *  # noqa: F403 - the live org fixtures
from nicegui import ui
from nicegui.testing import User
from tgzr.edge.nice_apps.hub import app as hub_app
from tgzr.edge.nice_apps.hub.app import state
from tgzr.edge.nice_apps.hub.source import HubSource, IndexSource, is_newer, search
from tgzr.edge.nice_client.app_manager import NiceAppManager
from tgzr.edge.nice_client.installer import InstallError, Origin, PackageInstaller, PackageState, PackageStatus
from tgzr.edge.nice_client.plugins import ENTRY_POINT_GROUP, load_plugins
from tgzr.libs.package_management.catalog import CatalogEntry, HubAction, HubActionContext, HubLinks, Kind

EP = EntryPoint("hub", "tgzr.edge.nice_apps.hub:HubPlugin", ENTRY_POINT_GROUP)


def entry(
    name: str, title: str, *, tagline: str = "", version: str = "1.0", topics=("other",), kinds=(Kind.APP,), **kw
) -> CatalogEntry:
    return CatalogEntry(
        name=name,
        distribution=name,
        version=version,
        key=name,
        title=title,
        tagline=tagline,
        topics=list(topics),
        kinds=list(kinds),
        index_url="https://pi.test/acme/beta",
        **kw,
    )


NOTES = entry(
    "acme-notes",
    "Notes",
    tagline="Write it down",
    topics=("productivity",),
    publisher="Acme",
    keywords=["memo"],
    links=HubLinks(website="https://acme.test", report_problem="https://acme.test/i"),
    description="Notes **for** the team.",
    provides=["A notes page"],
    seen_at=2,
)
REVIEW = entry("acme-review", "Review Room", tagline="Look at shots together", topics=("review",), seen_at=3)
THEME = entry("acme-theme", "Acme Look", kinds=(Kind.LOOK_AND_FEEL,), seen_at=1)
ORG = entry("org-tool", "Org Tool", tagline="Asked for by the org")


class FakeSource(HubSource):
    def __init__(self, entries: list[CatalogEntry]) -> None:
        self._entries = entries
        self.refreshed = 0
        self.why = ""
        self.cleared = 0
        self.clear_refused = ""

    def clear_cache(self) -> str:
        if not self.clear_refused:
            self.cleared += 1
        return self.clear_refused

    @property
    def unavailable(self) -> str:
        return self.why

    def entries(self) -> list[CatalogEntry]:
        return sorted(self._entries, key=lambda e: e.title.lower())

    def installed(self) -> list[CatalogEntry]:
        return []

    def asset(self, path: str | None) -> Path | None:
        return None

    def refresh(self, *, force: bool = False) -> None:
        self.refreshed += 1

    @property
    def refreshing(self) -> bool:
        return False

    @property
    def errors(self) -> dict[str, str]:
        return {}


class FakeInstaller(PackageInstaller):
    def __init__(self, app) -> None:  # noqa: ANN001
        super().__init__(app)
        self.states: dict[str, PackageStatus] = {
            "org-tool": PackageStatus("org-tool", PackageState.PROVIDED, "1.0", Origin.ORG)
        }
        self.calls: list[str] = []
        self.fail: InstallError | None = None
        self.built = False
        self.dev = False

    def dev_environment(self) -> bool:
        return self.dev

    def unavailable(self) -> str:
        return ""

    def indexes(self) -> tuple[str, ...]:
        return ("https://pi.test/acme/beta",)

    def status(self, name: str) -> PackageStatus:
        return self.states.get(name, PackageStatus(name, PackageState.AVAILABLE, None))

    def install(self, name: str) -> None:
        self.calls.append(f"install {name}")
        if self.fail:
            raise self.fail
        base = name.split(">", 1)[0]
        self.states[base] = PackageStatus(base, PackageState.INSTALL_PENDING, None)
        self.built = True

    def remove(self, name: str) -> None:
        self.calls.append(f"remove {name}")
        self.states[name] = PackageStatus(name, PackageState.REMOVE_PENDING, "1.0")
        self.built = True

    @property
    def restart_needed(self) -> bool:
        return self.built

    def restart(self) -> None:
        self.calls.append("restart")


def test_the_entry_point_is_declared():
    declared = [ep.value for ep in entry_points(group=ENTRY_POINT_GROUP) if ep.name == "hub"]
    assert declared == ["tgzr.edge.nice_apps.hub:HubPlugin"]


def test_search():
    entries = [NOTES, REVIEW, THEME]
    assert search(entries, "notes") == [NOTES]
    assert search(entries, "MEMO") == [NOTES]  # a keyword
    assert search(entries, "shots together") == [REVIEW]
    # the title counts more than the publisher, which counts more than the package name
    assert search(entries, "acme") == [THEME, NOTES, REVIEW]
    assert search(entries, "notes review") == []
    assert search(entries, "  ") == entries


def test_is_newer():
    assert is_newer("1.1", "1.0") and not is_newer("1.0", "1.0") and not is_newer("1.0", None)


def test_index_source_refreshes_in_the_background(tmp_path):
    import httpx

    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(str(req.url))
        return httpx.Response(503)

    src = IndexSource(
        tmp_path,
        lambda: ("https://pi.test/acme/beta",),
        http_factory=lambda: httpx.Client(transport=httpx.MockTransport(handler)),
    )
    v = src.version
    src.refresh()
    deadline = time.time() + 5
    while src.refreshing and time.time() < deadline:
        time.sleep(0.01)
    assert calls and src.version > v
    assert "pi.test" in src.errors["https://pi.test/acme/beta"]
    calls.clear()
    src.refresh()  # read moments ago (even unsuccessfully): not again
    assert not src.refreshing and calls == []
    assert src.entries() == []


def test_index_source_asks_for_the_indexes_when_it_has_none(tmp_path):
    import httpx

    known: list[str] = []
    asked: list[int] = []
    read: list[str] = []

    def load() -> str:
        asked.append(1)
        if len(asked) == 1:
            return "Sign in to your organization to see its apps."
        known.append("https://pi.test/acme/beta")
        return ""

    def handler(req: httpx.Request) -> httpx.Response:
        read.append(str(req.url))
        return httpx.Response(503)

    src = IndexSource(
        tmp_path,
        lambda: tuple(known),
        load=load,
        http_factory=lambda: httpx.Client(transport=httpx.MockTransport(handler)),
    )

    def settle() -> None:
        deadline = time.time() + 5
        while src.refreshing and time.time() < deadline:
            time.sleep(0.01)

    src.refresh()
    settle()
    assert src.unavailable == "Sign in to your organization to see its apps." and read == []
    src.refresh()  # signed in since: asked again, then the index is read
    settle()
    assert asked == [1, 1] and src.unavailable == "" and read
    read.clear()
    src.refresh()  # known and read moments ago: neither asked nor read
    settle()
    assert asked == [1, 1] and read == []


def test_images_are_served_from_the_assets_route(tmp_path, monkeypatch):
    import importlib

    module = importlib.import_module("tgzr.edge.nice_apps.hub.app")
    icon = tmp_path / "abc" / "hub_assets" / "my icon.svg"
    icon.parent.mkdir(parents=True)
    icon.write_text("<svg/>")
    monkeypatch.setattr(state, "assets", tmp_path.resolve())
    assert module.file_url(icon) == f"{module.ASSETS_URL}/abc/hub_assets/my%20icon.svg"


@pytest.fixture
async def env(monkeypatch):
    import importlib

    module = importlib.import_module("tgzr.edge.nice_apps.hub.app")  # the package's `app` is the NiceApp

    monkeypatch.setattr(module, "POLL", 0.05)
    fake_source = FakeSource([NOTES, REVIEW, THEME, ORG])
    state.source = fake_source
    holder: dict[str, FakeInstaller] = {}

    class Bound(FakeInstaller):
        pass

    report = load_plugins([EP])
    assert report.refused == []
    inst = Bound(hub_app)
    manager = NiceAppManager(report, services={PackageInstaller: inst})
    manager.setup(org_url="https://org.test")
    await manager.startup()
    holder["inst"] = inst

    @ui.page("/")
    @ui.page("/{_:path}")
    async def root() -> None:
        async def enter(app) -> bool:
            return True

        ui.sub_pages(manager.routes(enter))
        await manager.connect()

    yield fake_source, inst
    state.source = None
    state.busy.clear()
    state.kind_filter = None


async def test_discover(user: User, env):
    src, _ = env
    await user.open("/apps/hub")
    await user.should_see(marker="hub-all")
    await user.should_see(marker="card-acme-notes")
    await user.should_see(marker="card-acme-theme")  # in Everything; the type filter picks a kind
    user.find(marker="hub-type-look_and_feel").click()
    await user.should_see(marker="card-acme-theme")
    await user.should_not_see(marker="card-acme-notes")
    user.find(marker="hub-type-all").click()
    await user.should_see(marker="card-acme-notes")
    await user.should_see(marker="topic-review")
    assert src.refreshed >= 1
    user.find(marker="hub-search").type("shots")
    await user.should_see(marker="hub-results")
    await user.should_not_see(marker="card-acme-notes")
    await user.should_see(marker="card-acme-review")
    user.find(marker="hub-search").clear().type("zzz")
    await user.should_see(marker="hub-no-results")


async def test_discover_says_why_there_are_no_apps(user: User, env):
    src, _ = env
    src._entries = []
    src.why = "Sign in to your organization to see its apps."
    await user.open("/apps/hub")
    await user.should_see("Sign in to your organization to see its apps.", marker="hub-unavailable")
    src.why = ""
    await user.open("/apps/hub")
    await user.should_see("No apps yet.")


async def test_get_an_app(user: User, env):
    _, inst = env
    await user.open("/apps/hub/app/acme-notes")
    await user.should_see("Notes", marker="hub-app-title")
    await user.should_see("Write it down", marker="hub-app-tagline")
    await user.should_see("Acme", marker="hub-app-publisher")
    await user.should_see("A notes page")
    await user.should_see(marker="hub-link-Website")
    await user.should_see(marker="hub-link-Report a problem")
    await user.should_not_see(marker="hub-link-Community")
    user.find(marker="hub-get").click()
    await user.should_see(marker="hub-pending")
    assert inst.calls == ["install acme-notes"]
    await user.should_see(marker="hub-restart-banner")
    user.find(marker="hub-restart").click()
    await asyncio.sleep(0.05)
    assert inst.calls[-1] == "restart"


async def test_a_failed_install_says_why(user: User, env):
    _, inst = env
    inst.fail = InstallError("It does not work with what is already installed.", "× No solution found")
    await user.open("/apps/hub/app/acme-review")
    user.find(marker="hub-get").click()
    await user.should_see("It does not work with what is already installed.", marker="hub-error-message")
    await user.should_see(marker="hub-get")  # nothing changed
    await user.should_not_see(marker="hub-restart-banner")


async def test_installed_update_and_remove(user: User, env):
    _, inst = env
    inst.states["acme-notes"] = PackageStatus("acme-notes", PackageState.INSTALLED, "0.9")
    await user.open("/apps/hub/installed")
    await user.should_see(marker="installed-acme-notes")
    await user.should_see("1 update available", marker="hub-updates-count")
    await user.should_see(marker="installed-org-tool")
    await user.should_see("Provided by your organization", marker="hub-provided")
    await user.should_not_see(marker="installed-acme-review")
    user.find(marker="hub-update").click()
    await user.should_see(marker="hub-pending")
    assert inst.calls == ["install acme-notes>=1.0"]


async def test_remove(user: User, env):
    _, inst = env
    inst.states["acme-notes"] = PackageStatus("acme-notes", PackageState.INSTALLED, "1.0")
    await user.open("/apps/hub/app/acme-notes")
    await user.should_see(marker="hub-installed")
    user.find(marker="hub-remove").click()
    await user.should_see("Removed: restart to finish", marker="hub-pending")
    assert inst.calls == ["remove acme-notes"]


async def test_an_unknown_app(user: User, env):
    await user.open("/apps/hub/app/nothing-here")
    await user.should_see(marker="hub-unknown")


async def test_topic_page(user: User, env):
    await user.open("/apps/hub/topic/review")
    await user.should_see(marker="card-acme-review")
    await user.should_not_see(marker="card-acme-notes")


BOARD = entry(
    "acme-board",
    "Board",
    org_modules=["tasks>=1.0"],
    permissions={"tasks:read": "See the tasks", "tasks:write": "Assign tasks"},
)


def text_of(user: User, marker: str) -> str:
    [row] = user.find(marker=marker).elements
    return " ".join(e.text for e in row.descendants() if hasattr(e, "text"))


async def test_what_an_app_needs_from_the_org(user: User, env, monkeypatch):
    import importlib

    module = importlib.import_module("tgzr.edge.nice_apps.hub.app")
    src, _ = env
    src._entries.append(BOARD)
    asked: list[list[str]] = []

    def facts(modules: dict[str, str], granted: dict[str, bool]):
        def org_facts(permissions=()):
            asked.append(list(permissions))
            return module.OrgFacts(modules, granted)

        return org_facts

    monkeypatch.setattr(module, "org_facts", facts({"tasks": "0.9"}, {"tasks:read": True, "tasks:write": False}))
    await user.open("/apps/hub/app/acme-board")
    await user.should_see("tasks>=1.0 (the org has 0.9)", marker="hub-modules-warning")
    assert asked == [["tasks:read", "tasks:write"]]  # the org is asked about each declared one
    assert "ask an admin" in text_of(user, "hub-needs-module-tasks>=1.0")
    assert "not granted" not in text_of(user, "hub-needs-permission-tasks:read")
    assert "not granted to you across the organization" in text_of(user, "hub-needs-permission-tasks:write")
    await user.should_see(marker="hub-get")  # information only: the install is not blocked

    # The org meets it, and grants both (by a role or a relation: the org decides).
    monkeypatch.setattr(module, "org_facts", facts({"tasks": "1.1"}, {"tasks:read": True, "tasks:write": True}))
    await user.open("/apps/hub/app/acme-board")
    await user.should_see(marker="hub-needs")
    await user.should_not_see(marker="hub-modules-warning")
    await user.should_not_see(marker="hub-module-missing")
    await user.should_not_see(marker="hub-permission-not-held")

    # The org cannot say: the needs are listed, nothing is marked.
    monkeypatch.setattr(module, "org_facts", lambda permissions=(): None)
    await user.open("/apps/hub/app/acme-board")
    await user.should_see(marker="hub-needs-permission-tasks:write")
    await user.should_not_see(marker="hub-modules-warning")
    await user.should_not_see(marker="hub-permission-not-held")


def test_org_facts_without_a_session():
    import importlib

    module = importlib.import_module("tgzr.edge.nice_apps.hub.app")
    assert module.org_facts() is None  # not set up, or not signed in: no facts, no error


def test_org_facts_ask_the_org(nc_live, issuer):
    """bob is a member with no role: entities:read comes from the members' relation
    binding, not a role, and the org says so (access.check); entities:admin it does not grant."""
    import importlib

    from nc_helpers import FakeAgent, client_runtime

    module = importlib.import_module("tgzr.edge.nice_apps.hub.app")
    url, _ids = nc_live
    client_runtime(url, issuer.token(sub="bob"), plugins=[hub_app], agent=FakeAgent())
    facts = module.org_facts(["entities:read", "entities:admin"])
    assert facts is not None and "entities" in facts.modules
    assert facts.granted == {"entities:read": True, "entities:admin": False}


async def test_editable_installs_and_the_dev_environment(user: User, env):
    _src, inst = env
    inst.states["acme-notes"] = PackageStatus(
        "acme-notes", PackageState.INSTALLED, "0.9.dev1", editable="/work/acme-notes/src"
    )
    await user.open("/apps/hub/app/acme-notes")
    await user.should_see("0.9.dev1 (editable, from /work/acme-notes/src)", marker="hub-installed-editable")
    await user.should_see(marker="hub-update")
    await user.should_not_see(marker="hub-dev-warning")  # not a --dev-repo client

    inst.dev = True
    await user.open("/apps/hub/app/acme-notes")
    await user.should_see("updating or removing here does not replace it", marker="hub-dev-warning")
    await user.should_see(marker="hub-update")  # a warning, not a block

    await user.open("/apps/hub/app/acme-review")  # not installed: Get, saved for later
    await user.should_see(marker="hub-get")
    await user.should_see("applies when TGZR runs without it", marker="hub-dev-warning")


async def test_preferences_clear_the_cache(user: User, env):
    src, _ = env
    await user.open("/apps/hub/preferences")
    await user.should_see(marker="hub-preferences-cache")
    user.find(marker="hub-clear-cache").click()
    await user.should_see("Cache cleared")
    assert src.cleared == 1
    src.clear_refused = "The hub is reading the package indexes: try again in a moment."
    user.find(marker="hub-clear-cache").click()
    await user.should_see("try again in a moment")
    assert src.cleared == 1


def test_index_source_clear_cache(tmp_path, monkeypatch):
    src = IndexSource(tmp_path, lambda: ("https://pi.test/acme/beta",))
    forced: list[bool] = []
    monkeypatch.setattr(src, "refresh", lambda *, force=False: forced.append(force))
    cleared: list[int] = []
    monkeypatch.setattr(src.catalog, "clear", lambda: cleared.append(1))
    assert src.clear_cache() == "" and cleared == [1] and forced == [True]

    class Busy:
        def is_alive(self) -> bool:
            return True

    src._thread = Busy()  # a refresh is running: not now
    assert "try again" in src.clear_cache() and cleared == [1]


OTHER = entry("other-paint", "Paint", publisher="Other Studio").model_copy(
    update={"index_url": "https://pi.test/other/beta"}
)


def test_source_labels_and_slugs():
    import importlib

    module = importlib.import_module("tgzr.edge.nice_apps.hub.app")
    assert module.source_label("https://pi.public.tgzr.net/andartech/beta") == "andartech/beta"
    assert module.source_label("https://pi.test/acme/beta/+simple/") == "acme/beta"
    assert module.source_label("https://pkgs.example/") == "pkgs.example"
    assert module.source_label("") == "This computer"
    assert module.slug("Other Studio") == "other-studio" and module.slug("andartech/beta") == "andartech-beta"


async def test_browse_by_publisher_and_source(user: User, env):
    src, _ = env
    src._entries.append(OTHER)
    await user.open("/apps/hub")
    await user.should_see(marker="hub-publishers")
    await user.should_see(marker="publisher-acme")
    await user.should_see(marker="hub-sources")
    await user.should_see("other/beta", marker="source-other-beta")

    user.find(marker="publisher-other-studio").click()
    await user.should_see("Other Studio")
    await user.should_see(marker="card-other-paint")
    await user.should_not_see(marker="card-acme-notes")

    await user.open("/apps/hub/source/acme-beta")
    await user.should_see("From acme/beta")
    await user.should_see(marker="card-acme-notes")
    await user.should_not_see(marker="card-other-paint")

    await user.open("/apps/hub/app/acme-notes")
    user.find(marker="hub-app-publisher").click()  # the publisher's name leads to its apps
    await user.should_see(marker="card-acme-notes")
    await user.should_not_see(marker="card-other-paint")


async def test_one_publisher_only_offers_no_browsing(user: User, env):
    await user.open("/apps/hub")
    await user.should_see(marker="hub-all")
    await user.should_not_see(marker="hub-publishers")  # Acme only
    await user.should_not_see(marker="hub-sources")  # one index only


TASKS_MODULE = entry(
    "acme-tasks",
    "Tasks",
    kinds=(Kind.ORG_MODULE,),
    publisher="Acme",
    tagline="Tasks for the team",
    namespace="tasks",
    extras=["org"],
)
SYNC_REACTOR = entry(
    "acme-sync",
    "Sync",
    kinds=(Kind.REACTOR,),
    publisher="Acme",
    commands=["acme-sync"],
    links=HubLinks(documentation="https://acme.test/sync"),
)


async def test_org_modules_and_reactors_are_advertised_not_installed(user: User, env, monkeypatch):
    import importlib

    module = importlib.import_module("tgzr.edge.nice_apps.hub.app")
    src, inst = env
    src._entries += [TASKS_MODULE, SYNC_REACTOR]
    await user.open("/apps/hub")
    await user.should_see("Org module", marker="badge-acme-tasks-org_module")  # mixed in, badged
    await user.should_see("Reactor", marker="badge-acme-sync-reactor")
    await user.should_see("App", marker="badge-acme-notes-app")  # every kind has its chip
    await user.should_see("Look and feel", marker="badge-acme-theme-look_and_feel")
    user.find(marker="hub-type-org_module").click()
    await user.should_see(marker="card-acme-tasks")
    await user.should_not_see(marker="card-acme-sync")

    monkeypatch.setattr(module, "org_facts", lambda permissions=(): module.OrgFacts({"tasks": "1.2.0"}, {}))
    await user.open("/apps/hub/app/acme-tasks")
    await user.should_see("module version 1.2.0", marker="hub-module-installed")
    await user.should_not_see(marker="hub-get")
    monkeypatch.setattr(module, "org_facts", lambda permissions=(): module.OrgFacts({}, {}))
    await user.open("/apps/hub/app/acme-tasks")
    await user.should_see(marker="hub-module-not-installed")
    await user.should_see("acme-tasks[org]==1.0 --index https://pi.test/acme/beta", marker="hub-module-requirement")

    await user.open("/apps/hub/app/acme-sync")
    await user.should_see(
        "uvx --index https://pi.test/acme/beta --from acme-sync==1.0 acme-sync", marker="hub-reactor-command"
    )
    await user.should_see(marker="hub-reactor-docs")
    await user.should_not_see(marker="hub-get")

    await user.open("/apps/hub/publisher/acme")  # the type filter on the filtered pages too
    await user.should_see(marker="hub-type-reactor")


async def test_an_apps_needed_module_links_to_its_page(user: User, env, monkeypatch):
    import importlib

    module = importlib.import_module("tgzr.edge.nice_apps.hub.app")
    src, _ = env
    src._entries += [BOARD, TASKS_MODULE]
    monkeypatch.setattr(module, "org_facts", lambda permissions=(): None)
    await user.open("/apps/hub/app/acme-board")
    user.find(marker="hub-needs-module-link-tasks").click()
    await user.should_see(marker="hub-org-side")


async def test_the_type_filter_follows_from_page_to_page(user: User, env):
    src, _ = env
    src._entries += [TASKS_MODULE, SYNC_REACTOR]
    await user.open("/apps/hub")
    user.find(marker="hub-type-org_module").click()
    await user.should_not_see(marker="card-acme-notes")
    await user.open("/apps/hub/publisher/acme")  # another page: the same filter
    await user.should_see(marker="card-acme-tasks")
    await user.should_not_see(marker="card-acme-notes")
    await user.should_not_see(marker="card-acme-sync")
    await user.open("/apps/hub/topic/review")  # no module there: everything shown, the choice kept
    await user.should_see(marker="card-acme-review")
    await user.open("/apps/hub")
    await user.should_not_see(marker="card-acme-notes")


MOTD = "acme.motd.MotdService"
MOTD_BASE = entry("acme-motd", "Message of the day", services_provided={MOTD: "A message of the day"})
MOTD_EMOJI = entry("acme-motd-emoji", "Emoji MOTD", services_provided={MOTD: "A message of the day"})
MOTD_WIDGET = entry(
    "acme-motd-widget",
    "MOTD widget",
    services_required={MOTD: "A message of the day", "tgzr.edge.nice_client.host.Host": "The desktop"},
)


async def test_an_apps_services_and_the_apps_on_the_other_side(user: User, env):
    src, _ = env
    src._entries += [MOTD_BASE, MOTD_EMOJI, MOTD_WIDGET]
    await user.open("/apps/hub/app/acme-motd")
    await user.should_see("Provides: A message of the day", marker=f"hub-service-provides-{MOTD}")
    await user.should_see(marker=f"hub-service-users-{MOTD}")  # used by the widget
    await user.should_see(marker=f"hub-service-alternatives-{MOTD}")  # also provided by the emoji one
    await user.should_see(marker="hub-service-link-acme-motd-widget")

    await user.open("/apps/hub/app/acme-motd-widget")
    await user.should_see("Needs: A message of the day", marker=f"hub-service-requires-{MOTD}")
    await user.should_see(marker=f"hub-service-providers-{MOTD}")
    await user.should_see("Provided by TGZR", marker="hub-service-builtin-tgzr.edge.nice_client.host.Host")
    user.find(marker="hub-service-link-acme-motd-emoji").click()  # to a provider's page
    await user.should_see("Emoji MOTD", marker="hub-app-title")


async def test_a_needed_service_no_app_provides_is_flagged(user: User, env):
    src, _ = env
    src._entries.append(MOTD_WIDGET)
    await user.open("/apps/hub/app/acme-motd-widget")
    await user.should_see(marker=f"hub-service-unprovided-{MOTD}")


BROWSER = entry(
    "acme-browser",
    "Browser",
    action_contexts={"browser.detail": HubActionContext(title="Details", item="EntityRef")},
)
SUBMIT = entry(
    "acme-submit",
    "Submit actions",
    kinds=(Kind.EXTENSION,),
    has_hub_data=True,
    actions={
        "submit.submit": HubAction(title="Submit for review", contexts=["browser.*"]),
        "submit.elsewhere": HubAction(title="Elsewhere", contexts=["nowhere.*"]),
        "submit.blender": HubAction(title="Open in Blender", contexts=["manage.context"]),
    },
)


async def test_extensions_are_listed_installed_and_show_their_actions(user: User, env):
    """V3-D59: an action package is an extension; its actions and the apps on the other side."""
    src, inst = env
    src._entries += [BROWSER, SUBMIT]
    await user.open("/apps/hub")
    await user.should_see("Extension", marker="badge-acme-submit-extension")
    user.find(marker="hub-type-extension").click()
    await user.should_see(marker="card-acme-submit")
    await user.should_not_see(marker="card-acme-browser")

    await user.open("/apps/hub/app/acme-submit")
    await user.should_see("3 actions in other apps")
    await user.should_see("Adds: Submit for review", marker="hub-action-submit.submit")
    await user.should_see(marker="hub-action-hosts-submit.submit")
    await user.should_see(marker="hub-action-nohost-submit.elsewhere")
    await user.should_see(marker="hub-action-builtin-submit.blender")
    await user.should_see(marker="hub-get")  # installed like an app
    user.find(marker="hub-get").click()
    await user.should_see(marker="hub-pending")
    assert inst.calls == ["install acme-submit"]

    await user.open("/apps/hub/app/acme-browser")
    await user.should_see("Offers a place for actions: Details", marker="hub-action-context-browser.detail")
    user.find(marker="hub-action-link-acme-submit").click()
    await user.should_see("Submit actions", marker="hub-app-title")


async def test_a_deprecated_package_is_marked_and_never_featured(user: User, env):
    old = entry(
        "acme-old",
        "Old Tool",
        tagline="The old way",
        screenshots=["old.png"],  # would be featured
        deprecated="Replaced by Notes: install Notes instead",
    )
    src, _ = env
    src._entries += [old]
    await user.open("/apps/hub")
    await user.should_see(marker="card-acme-old")
    await user.should_see(marker="badge-acme-old-deprecated")
    await user.should_not_see(marker="featured-acme-old")
    await user.open("/apps/hub/app/acme-old")
    await user.should_see("Deprecated: Replaced by Notes: install Notes instead", marker="hub-app-deprecated")

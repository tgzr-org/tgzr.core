"""The hub's catalog (D70): hub data, fallbacks, crawling, the cache."""

from __future__ import annotations

import hashlib
import io
import zipfile
from pathlib import Path

import httpx
import pytest
from tgzr.libs.package_management.catalog import (
    READER_VERSION,
    Catalog,
    HubDataError,
    Kind,
    build_entry,
    humanize,
    list_projects,
    parse_hub_data,
    read_distribution,
    read_wheel,
)
from tgzr.libs.package_management.index import IndexUnavailable
from tgzr.libs.package_management.org_modules import unmet_modules

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
STAGE = "https://pi.test/acme/beta"


def wheel(
    name: str = "acme.notes",
    version: str = "1.0",
    *,
    summary: str = "Notes for the team",
    readme: str = "",
    urls: tuple[str, ...] = (),
    author: str = "",
    entry_points: str = '[tgzr.edge.nice_client.plugins]\nnotes = "acme.notes:Plugin"\n',
    hub: str | None = None,
    files: dict[str, bytes] | None = None,
) -> bytes:
    dist = name.replace("-", "_").replace(".", "_")
    info = f"{dist}-{version}.dist-info"
    meta = f"Metadata-Version: 2.4\nName: {name}\nVersion: {version}\nSummary: {summary}\n"
    meta += "".join(f"Project-URL: {u}\n" for u in urls)
    if author:
        meta += f"Author-email: {author}\n"
    meta += f"Description-Content-Type: text/markdown\n\n{readme}"
    pkg = name.replace(".", "/").replace("-", "_")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(f"{pkg}/__init__.py", "")
        z.writestr(f"{info}/METADATA", meta)
        if entry_points:
            z.writestr(f"{info}/entry_points.txt", entry_points.replace('"', ""))
        if hub is not None:
            z.writestr(f"{pkg}/tgzr_hub_data.toml", hub)
        for rel, data in (files or {}).items():
            z.writestr(f"{pkg}/{rel}", data)
    return buf.getvalue()


# -- hub data -----------------------------------------------------------------------------


def test_hub_data_is_strict():
    with pytest.raises(HubDataError, match="tittle"):
        parse_hub_data('tittle = "Notes"')
    with pytest.raises(HubDataError, match="unknown topics"):
        parse_hub_data('topics = ["gaming"]')
    with pytest.raises(HubDataError, match="http"):
        parse_hub_data('[links]\nwebsite = "javascript:alert(1)"')
    with pytest.raises(HubDataError, match="relative"):
        parse_hub_data('icon = "../../etc/passwd"')
    with pytest.raises(HubDataError, match="not valid TOML"):
        parse_hub_data("title = ")


def test_a_deprecated_package_says_why():
    e = build_entry(read_wheel(wheel(hub='deprecated = "Replaced by Native Apps"\n')), key="k")
    assert e.deprecated == "Replaced by Native Apps"
    assert build_entry(read_wheel(wheel(hub='title = "Notes"\n')), key="k").deprecated == ""
    with pytest.raises(ValueError, match="say why, and what to use instead"):
        parse_hub_data('deprecated = "  "')


def test_hub_data_org_modules_and_permissions():
    hub = parse_hub_data(
        'org_modules = ["tasks>=1.0,<2", "directory"]\n[permissions]\n"tasks:write" = "Assign tasks"\n'
    )
    assert hub.org_modules == ["tasks>=1.0,<2", "directory"]
    assert hub.permissions == {"tasks:write": "Assign tasks"}
    with pytest.raises(HubDataError, match="not a module namespace"):
        parse_hub_data('org_modules = ["Tasks-Pro"]')
    with pytest.raises(HubDataError, match="only a module namespace"):
        parse_hub_data('org_modules = ["tasks[org]"]')
    with pytest.raises(HubDataError, match="invalid permission"):
        parse_hub_data('[permissions]\n"write tasks" = "Assign tasks"\n')
    data = wheel(hub='org_modules = ["tasks>=1.0"]\n[permissions]\n"tasks:write" = "Assign tasks"\n')
    e = build_entry(read_wheel(data), key="k", assets_prefix="k")
    assert (e.org_modules, e.permissions) == (["tasks>=1.0"], {"tasks:write": "Assign tasks"})


def test_unmet_org_modules():
    org = {"tasks": "1.2.0", "directory": "0.9"}
    assert unmet_modules(["tasks", "tasks>=1.0,<2"], org) == []
    assert unmet_modules(["notes", "directory>=1.0"], org) == [
        "notes (not installed)",
        "directory>=1.0 (the org has 0.9)",
    ]
    with pytest.raises(ValueError, match="invalid module spec"):
        unmet_modules(["tasks >= one"], org)


def test_the_hub_data_wins():
    data = wheel(
        hub='title = "Notes"\ntagline = "Write it down"\npublisher = "Acme"\nicon = "hub/icon.png"\n'
        'screenshots = ["hub/one.png"]\ntopics = ["productivity"]\nprovides = ["A notes page"]\n'
        '[links]\ncommunity = "https://forum.acme.test"\n',
        files={"hub/icon.png": PNG, "hub/one.png": PNG},
        urls=("Homepage, https://acme.test", "Issues, https://acme.test/issues"),
    )
    info = read_wheel(data)
    assert info.hub_data_error == "" and set(info.assets) == {"hub/icon.png", "hub/one.png"}
    e = build_entry(info, key="k", assets_prefix="k")
    assert (e.title, e.tagline, e.publisher, e.topics, e.provides) == (
        "Notes",
        "Write it down",
        "Acme",
        ["productivity"],
        ["A notes page"],
    )
    assert e.icon == "k/hub/icon.png" and e.screenshots == ["k/hub/one.png"]
    assert e.links.community == "https://forum.acme.test"
    assert e.links.website == "https://acme.test"  # from project_urls
    assert e.links.report_problem == "https://acme.test/issues"
    assert e.kinds == [Kind.APP] and e.apps == ["notes"] and e.is_product and e.has_hub_data


def test_fallbacks_without_hub_data():
    readme = "# Team Notes\n\nShared notes.\n\n## Install\n\npip install acme.notes\n"
    e = build_entry(read_wheel(wheel(readme=readme, author='"Ada Lovelace" <ada@acme.test>')), key="k")
    assert e.title == "Team Notes"
    assert e.tagline == "Notes for the team"
    assert e.description.startswith("Shared notes.")  # the H1 is the title: not repeated
    assert e.publisher == "Ada Lovelace"  # never the address
    assert e.topics == ["other"] and e.icon is None and not e.has_hub_data
    assert e.initials == "TN"


def test_the_readme_title_is_skipped_when_it_is_the_package_name():
    e = build_entry(read_wheel(wheel(name="acme.team_notes", readme="# acme.team_notes\n\nHi")), key="k")
    # No title anywhere: the package name, not its last word ("tgzr.libs.naming" showed as "Naming").
    assert e.title == "acme.team_notes"
    assert humanize("tgzr.edge.nice-apps.example-motd") == "Example Motd"  # still hub-data init's suggestion


def test_a_marked_readme_section_is_the_description():
    readme = "# Notes\n\nFor developers.\n<!-- hub:start -->\nFor users.\n<!-- hub:end -->\nMore dev."
    assert build_entry(read_wheel(wheel(readme=readme)), key="k").description == "For users."


def test_bad_assets_are_reported_not_fatal():
    info = read_wheel(wheel(hub='icon = "icon.bmp"\nscreenshots = ["gone.png"]\ntitle = "Notes"'))
    assert "icon.bmp" in info.hub_data_error and "gone.png is not in the package" in info.hub_data_error
    e = build_entry(info, key="k")
    assert e.title == "Notes" and e.icon is None and e.problem


def test_libraries_are_not_products():
    e = build_entry(read_wheel(wheel(entry_points="")), key="k")
    assert e.kinds == [] and not e.is_product
    brand = build_entry(read_wheel(wheel(entry_points="[tgzr.libs.nice.branding]\nacme = acme.notes:B\n")), key="k")
    assert brand.kinds == [Kind.LOOK_AND_FEEL] and brand.is_product


def test_an_installed_distribution(tmp_path: Path):
    from importlib.metadata import PathDistribution

    site = tmp_path / "site"
    with zipfile.ZipFile(io.BytesIO(wheel(hub='title = "Notes"\nicon = "icon.png"', files={"icon.png": PNG}))) as z:
        z.extractall(site)
    info_dir = next(site.glob("*.dist-info"))
    (info_dir / "RECORD").write_text("acme/notes/tgzr_hub_data.toml,,\nacme/notes/icon.png,,\n")
    info = read_distribution(PathDistribution(info_dir))
    assert info.hub_data is not None and info.hub_data.title == "Notes" and info.assets == {"icon.png": PNG}


# -- crawling -----------------------------------------------------------------------------


class FakeIndex:
    """A devpi stage with a base: its own projects are acme-notes and acme-lib."""

    def __init__(self) -> None:
        self.wheels: dict[str, bytes] = {
            "acme_notes-1.0-py3-none-any.whl": wheel(version="1.0"),
            "acme_lib-2.0-py3-none-any.whl": wheel(name="acme.lib", version="2.0", entry_points=""),
        }
        self.calls: list[str] = []

    def add(self, filename: str, data: bytes) -> None:
        self.wheels[filename] = data

    def handler(self, req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        self.calls.append(url)
        if url == STAGE and "application/json" in req.headers.get("accept", ""):
            return httpx.Response(
                200,
                json={
                    "type": "indexconfig",
                    "result": {"type": "stage", "bases": ["root/pypi"], "projects": ["acme-notes", "acme.lib"]},
                },
            )
        if url.startswith(STAGE + "/+simple/"):
            project = url.removeprefix(STAGE + "/+simple/").strip("/")
            prefix = project.replace("-", "_") + "-"
            files = [
                {"filename": f, "url": f"../../+f/{f}", "hashes": {"sha256": hashlib.sha256(d).hexdigest()}}
                for f, d in self.wheels.items()
                if f.startswith(prefix)
            ]
            if not files:
                return httpx.Response(404)
            return httpx.Response(
                200,
                json={"meta": {"api-version": "1.0"}, "files": files},
                headers={"content-type": "application/vnd.pypi.simple.v1+json"},
            )
        if "/+f/" in url:
            return httpx.Response(200, content=self.wheels[url.rsplit("/", 1)[1]])
        return httpx.Response(404)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))


def test_a_devpi_stage_lists_its_own_projects():
    listing = list_projects(STAGE, FakeIndex().client())
    assert listing.names == ["acme-lib", "acme-notes"] and listing.simple_url == STAGE + "/+simple"


def test_a_plain_simple_index():
    def handler(req: httpx.Request) -> httpx.Response:
        if str(req.url) == "https://pkgs.test/simple/":
            return httpx.Response(
                200,
                json={"projects": [{"name": "A.B"}, {"name": "c"}]},
                headers={"content-type": "application/vnd.pypi.simple.v1+json"},
            )
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    listing = list_projects("https://pkgs.test/simple", client, limit=2)
    assert listing.names == ["a-b", "c"] and listing.simple_url == "https://pkgs.test/simple"
    # More projects than the limit: a public index (pypi.org), not a publisher's.
    with pytest.raises(IndexUnavailable, match="more than 1 projects"):
        list_projects("https://pkgs.test/simple", client, limit=1)


def test_a_huge_simple_root_is_refused_without_reading_it_all():
    sent = []

    def chunks():
        for _ in range(100):  # 100 x 64 KB: more than MAX_LISTING_BYTES
            sent.append(1)
            yield b'<a href="/simple/x/">x</a>' * 2500

    def handler(req: httpx.Request) -> httpx.Response:
        if str(req.url) == "https://pypi.test/simple/":
            return httpx.Response(200, content=chunks(), headers={"content-type": "text/html"})
        return httpx.Response(404)

    with pytest.raises(IndexUnavailable, match="not a publisher's index"):
        list_projects("https://pypi.test/simple", httpx.Client(transport=httpx.MockTransport(handler)))
    assert len(sent) < 100  # stopped reading past the cap


def test_refresh_records_a_refused_index_as_its_error(tmp_path: Path):
    def handler(req: httpx.Request) -> httpx.Response:
        if str(req.url) == "https://pkgs.test/simple/":
            names = [{"name": f"p{i}"} for i in range(3)]
            return httpx.Response(
                200, json={"projects": names}, headers={"content-type": "application/vnd.pypi.simple.v1+json"}
            )
        return httpx.Response(404)

    catalog = Catalog(tmp_path, max_projects=2)
    report = catalog.refresh("https://pkgs.test/simple", httpx.Client(transport=httpx.MockTransport(handler)))
    assert "more than 2 projects" in report.error and report.read == 0


def test_refresh_reads_each_release_once(tmp_path: Path):
    index = FakeIndex()
    catalog = Catalog(tmp_path)
    report = catalog.refresh(STAGE, index.client())
    assert (report.projects, report.read, report.problems) == (2, 2, {})
    [notes] = catalog.entries([STAGE])
    assert notes.name == "acme-notes" and notes.index_url == STAGE
    assert [e.name for e in catalog.entries([STAGE], products_only=False)] == ["acme-lib", "acme-notes"]

    index.calls.clear()
    assert catalog.refresh(STAGE, index.client()).read == 0  # nothing new: no download
    assert not any("/+f/" in c for c in index.calls)

    index.add("acme_notes-1.1-py3-none-any.whl", wheel(version="1.1", hub='title = "Notes"'))
    index.add("acme_notes-2.0rc1-py3-none-any.whl", wheel(version="2.0rc1"))
    assert catalog.refresh(STAGE, index.client()).read == 1
    [notes] = catalog.entries([STAGE])
    assert (notes.version, notes.title) == ("1.1", "Notes")  # the pre-release is skipped

    reopened = Catalog(tmp_path)  # from disk
    assert [e.version for e in reopened.entries([STAGE])] == ["1.1"]


def test_clear_forgets_everything_read(tmp_path: Path):
    """An entry read wrong (e.g. by an older reader) is never read again: clearing
    the cache makes the next refresh read every wheel again."""
    index = FakeIndex()
    catalog = Catalog(tmp_path)
    catalog.refresh(STAGE, index.client())
    (catalog.assets_dir / "k").mkdir(parents=True, exist_ok=True)
    (catalog.assets_dir / "k" / "icon.png").write_bytes(b"x")
    v = catalog.version
    catalog.clear()
    assert catalog.entries([STAGE], products_only=False) == [] and catalog.status(STAGE) is None
    assert catalog.version > v and catalog.assets_dir.is_dir() and not any(catalog.assets_dir.iterdir())
    assert Catalog(tmp_path).entries([STAGE], products_only=False) == []  # on disk too
    index.calls.clear()
    assert catalog.refresh(STAGE, index.client()).read == 2  # every wheel read again


def test_an_unreachable_index_keeps_the_cache(tmp_path: Path):
    catalog = Catalog(tmp_path)
    catalog.refresh(STAGE, FakeIndex().client())
    down = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    report = catalog.refresh(STAGE, down)
    assert report.error and len(catalog.entries([STAGE])) == 1
    assert catalog.status(STAGE).error == report.error


def test_assets_are_cached_and_confined(tmp_path: Path):
    index = FakeIndex()
    index.wheels["acme_notes-1.0-py3-none-any.whl"] = wheel(hub='icon = "icon.png"', files={"icon.png": PNG})
    catalog = Catalog(tmp_path)
    catalog.refresh(STAGE, index.client())
    [notes] = catalog.entries([STAGE])
    path = catalog.asset(notes.icon)
    assert path is not None and path.read_bytes() == PNG
    assert catalog.asset("../catalog.json") is None


def test_big_wheels_are_skipped_once(tmp_path: Path):
    index = FakeIndex()
    catalog = Catalog(tmp_path, max_wheel_bytes=10)
    report = catalog.refresh(STAGE, index.client())
    assert set(report.problems) == {"acme-lib", "acme-notes"} and catalog.entries([STAGE]) == []
    index.calls.clear()
    catalog.refresh(STAGE, index.client())
    assert not any("/+f/" in c for c in index.calls)


def test_the_first_index_wins(tmp_path: Path):
    index = FakeIndex()
    catalog = Catalog(tmp_path)
    catalog.refresh(STAGE, index.client())
    other = STAGE.replace("acme", "zed")

    def handler(req: httpx.Request) -> httpx.Response:
        return index.handler(httpx.Request(req.method, str(req.url).replace(other, STAGE), headers=req.headers))

    catalog.refresh(other, httpx.Client(transport=httpx.MockTransport(handler)))
    assert [e.index_url for e in catalog.entries([other, STAGE])] == [other]


def test_a_theme_package_is_a_look_and_feel_product():
    data = wheel(entry_points='[tgzr.libs.nice.themes]\nmystudio = "acme_look:THEMES"\n')
    e = build_entry(read_wheel(data), key="k", assets_prefix="k")
    assert e.kinds == [Kind.LOOK_AND_FEEL] and e.is_product
    both = wheel(
        entry_points='[tgzr.libs.nice.branding]\nacme = "acme_look:AcmeBranding"\n'
        '[tgzr.libs.nice.themes]\nacme = "acme_look:THEMES"\n'
    )
    assert build_entry(read_wheel(both), key="k", assets_prefix="k").kinds == [Kind.LOOK_AND_FEEL]  # once


def test_org_modules_and_reactors_are_products_not_installable():
    module = build_entry(
        read_wheel(wheel(entry_points='[tgzr.orgs.modules]\ncommunity_module = "acme.server:module"\n')),
        key="m",
        assets_prefix="m",
    )
    assert module.kinds == [Kind.ORG_MODULE] and not module.installable
    assert module.namespace == "community_module"  # the entry point name, without hub data
    assert not module.is_product  # no hub data: not advertised (a library can hold a module as a side part)
    named = build_entry(
        read_wheel(
            wheel(
                entry_points='[tgzr.orgs.modules]\ncommunity_module = "acme.server:module"\n',
                hub='namespace = "community"\n',
            )
        ),
        key="n",
        assets_prefix="n",
    )
    assert named.namespace == "community" and named.is_product
    reactor = build_entry(
        read_wheel(
            wheel(
                entry_points='[tgzr.orgs.reactors]\nsync = "acme.cli:main"\n[console_scripts]\nacme-sync = "acme.cli:main"\n',
                hub='title = "Sync"\n',
            )
        ),
        key="r",
        assets_prefix="r",
    )
    assert reactor.kinds == [Kind.REACTOR] and reactor.is_product and not reactor.installable
    assert reactor.commands == ["acme-sync"]
    with pytest.raises(HubDataError, match="namespace"):
        parse_hub_data('namespace = "Not-A-Namespace"\n')


def test_extensions_are_listed_and_installable_only_with_hub_data():
    """V3-D59: an action or service package; a library holding one as a side part is not listed."""
    eps = '[tgzr.edge.actions]\nreview = "acme.actions:package"\n[tgzr.edge.services]\nnaming = "acme.s:package"\n'
    side_part = build_entry(read_wheel(wheel(entry_points=eps)), key="s", assets_prefix="s")
    assert side_part.kinds == [Kind.EXTENSION] and not side_part.is_product and not side_part.installable
    hub = (
        'title = "Review"\n[actions."review.submit"]\ntitle = "Submit for review"\ncontexts = ["entity_browser.*"]\n'
        '[action_contexts."review.queue"]\nkind = "menu"\nitem = "EntityRef"\n'
    )
    listed = build_entry(read_wheel(wheel(entry_points=eps, hub=hub)), key="l", assets_prefix="l")
    assert listed.is_product and listed.installable
    assert listed.actions["review.submit"].contexts == ["entity_browser.*"]
    assert listed.action_contexts["review.queue"].kind == "menu"
    module = build_entry(  # an org module with a service package for native apps
        read_wheel(wheel(entry_points=eps + '[tgzr.orgs.modules]\ndcc = "acme.m:module"\n', hub=hub)),
        key="m",
        assets_prefix="m",
    )
    assert module.kinds == [Kind.ORG_MODULE] and module.is_product and not module.installable
    with pytest.raises(HubDataError, match="action ids"):
        parse_hub_data('[actions."NoDot"]\ntitle = "x"\n')
    with pytest.raises(HubDataError, match="action context names or globs"):
        parse_hub_data('[actions."a.b"]\ntitle = "x"\ncontexts = ["a b"]\n')


def test_extras_are_read():
    data = wheel(name="acme.tickets")
    import io
    import zipfile

    buf = io.BytesIO(data)
    out = io.BytesIO()
    with zipfile.ZipFile(buf) as zin, zipfile.ZipFile(out, "w") as zout:
        for item in zin.infolist():
            content = zin.read(item.filename)
            if item.filename.endswith("/METADATA"):
                content = content.replace(b"Summary:", b"Provides-Extra: org\nSummary:")
            zout.writestr(item, content)
    assert build_entry(read_wheel(out.getvalue()), key="k", assets_prefix="k").extras == ["org"]


def test_an_entry_an_older_reader_wrote_is_read_again(tmp_path: Path):
    """The cache is shared by every org client of a home: an older hub may read a release
    first (refusing a hub data field it does not know). A newer reader reads it again."""
    import json

    index = FakeIndex()
    catalog = Catalog(tmp_path)
    catalog.refresh(STAGE, index.client())
    [notes] = catalog.entries([STAGE])
    assert notes.reader == READER_VERSION and not catalog.is_stale(STAGE, ttl=3600)
    path = tmp_path / "entries" / f"{notes.key}.json"
    data = json.loads(path.read_text())
    data["reader"] = 0  # as an older hub wrote it
    path.write_text(json.dumps(data))

    older = Catalog(tmp_path)
    assert older.entries([STAGE]) == [] and older.is_stale(STAGE, ttl=3600)  # not served; read now
    index.calls.clear()
    assert older.refresh(STAGE, index.client()).read == 1  # that wheel only
    [again] = older.entries([STAGE])
    assert again.reader == READER_VERSION


def test_hub_data_services():
    hub = parse_hub_data(
        '[services.provides]\n"acme.motd.MotdService" = "A message of the day"\n'
        '[services.requires]\n"tgzr.edge.nice_client.host.Host" = "The desktop"\n'
    )
    assert hub.services.provides == {"acme.motd.MotdService": "A message of the day"}
    with pytest.raises(HubDataError, match="not service contracts"):
        parse_hub_data('[services.provides]\n"not a class" = "x"\n')
    data = wheel(hub='[services.requires]\n"acme.motd.MotdService" = "A message of the day"\n')
    e = build_entry(read_wheel(data), key="k", assets_prefix="k")
    assert e.services_required == {"acme.motd.MotdService": "A message of the day"} and e.services_provided == {}

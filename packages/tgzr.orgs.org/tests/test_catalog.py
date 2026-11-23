"""Update check against the publishers' indexes (D47). Index reading itself is
tested in tgzr.libs.package_management."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
from tgzr.orgs.org.modules import catalog
from tgzr.orgs.org.modules.catalog import UpdateChecker
from tgzr.orgs.org.settings import OrgSettings

INDEX = "https://pkgs.example/simple"


def _files(*names: str, yanked: tuple[str, ...] = ()) -> list[dict]:
    return [{"filename": n, "yanked": n in yanked} for n in names]


def _json_index(files: list[dict], calls: list[str] | None = None) -> httpx.Client:
    def handler(req: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(str(req.url))
        if req.url.path != "/simple/acme-notes/":
            return httpx.Response(404)
        return httpx.Response(
            200,
            json={"meta": {"api-version": "1.1"}, "name": "acme-notes", "files": files},
            headers={"content-type": "application/vnd.pypi.simple.v1+json"},
        )

    return httpx.Client(transport=httpx.MockTransport(handler))


def _registry(**modules) -> SimpleNamespace:
    return SimpleNamespace(
        modules={
            ns: SimpleNamespace(module=SimpleNamespace(publisher=pub), distribution=dist, source=source)
            for ns, (dist, source, pub) in modules.items()
        }
    )


def test_checker(monkeypatch):
    monkeypatch.setattr(catalog, "dist_version", lambda dist: {"acme.notes": "1.0.0"}.get(dist))
    calls: list[str] = []
    http = _json_index(_files("acme_notes-1.0.0.tar.gz", "acme_notes-1.1.0.tar.gz"), calls)
    settings = OrgSettings(_env_file=None, trusted_publishers={"acme": INDEX})  # type: ignore[call-arg]
    reg = _registry(
        org=("tgzr.orgs.org", "core", "tgzr.orgs.org"),
        notes=("acme.notes", f"registry:{INDEX}", "acme"),
        dev=("acme.dev", "local:../dev", "acme"),
    )
    checker = UpdateChecker(settings, http=http)
    by_ns = {u.namespace: u for u in checker.check(reg)}
    assert by_ns["org"].error == "built in"
    assert by_ns["dev"].error == "local (editable)"
    notes = by_ns["notes"]
    assert (notes.installed, notes.latest, notes.index, notes.available) == ("1.0.0", "1.1.0", INDEX, True)
    assert notes.as_dict()["update_available"] is True
    # Cached until refresh.
    checker.check(reg)
    assert len(calls) == 1
    checker.check(reg, refresh=True)
    assert len(calls) == 2

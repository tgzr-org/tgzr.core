"""The hub data of a package: what the hub shows for it (D70).

* :func:`init_hub_data` writes a ``tgzr_hub_data.toml`` next to the package's
  ``__init__.py`` (the module its first tgzr entry point names), prefilled
  from ``pyproject.toml``.
* :func:`check_wheel` reads a built wheel exactly as the hub does and gives
  the store page's fields, where each one comes from, and the problems.
* :func:`sync_hub_data` writes what the code declares into the hub data
  (V3-D43, V3-D59): the client services (D65) of the apps and service
  packages, the actions of the apps and action packages, the action contexts
  the apps offer. It imports them in the project's own environment
  (``uv run``), which the hub never does. :func:`check_project` fails when the
  hub data no longer matches the code.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from tgzr.libs.package_management import uv_executable
from tgzr.libs.package_management.catalog import (
    HUB_DATA_FILE,
    KIND_GROUPS,
    TOPICS,
    CatalogEntry,
    build_entry,
    humanize,
    read_wheel,
)

__all__ = [
    "HubDataError",
    "HubReport",
    "build_wheel",
    "check_wheel",
    "code_differences",
    "code_facts",
    "init_hub_data",
    "package_dir",
    "project_facts",
    "sync_hub_data",
]

# The entry point groups whose code the hub data describes (apps, action and service packages).
CODE_GROUPS = ("tgzr.edge.nice_client.plugins", "tgzr.edge.actions", "tgzr.edge.services")

# Run in the project's environment (``uv run``) or in this process: what the code declares, as
# {"provides": {contract: title}, "requires": {...}, "actions": {full id: {"title", "contexts"}},
# "action_contexts": {full name: {"title", "kind", "item", "selection"}}}. Self-contained: the
# project's environment has the client and the apps, not tgzr.tools.devops.
_CODE_SCRIPT = """
def facts(distribution):
    from importlib import metadata

    def title(contract):
        doc = (contract.__doc__ or "").strip().splitlines()
        return (doc[0].strip().rstrip(".") if doc and doc[0].strip() else contract.__qualname__)

    def cid(c):
        return c.__module__ + "." + c.__qualname__

    def action(a, provider):
        return provider + "." + a.id, {"title": a.title, "contexts": list(a.contexts)}

    out = {"provides": {}, "requires": {}, "actions": {}, "action_contexts": {}}
    for ep in metadata.distribution(distribution).entry_points:
        if ep.group == "tgzr.edge.nice_client.plugins":
            app = ep.load()().get_app()
            provisions, requires = app.provisions, app.requirements
            for a in getattr(app, "actions", {}).values():
                key, value = action(a, app.name)
                out["actions"][key] = value
            for c in getattr(app, "action_contexts", {}).values():
                out["action_contexts"][c.full_name] = {
                    "title": c.title,
                    "kind": c.kind,
                    "item": c.item.__name__ if c.item is not None else "",
                    "selection": c.selection,
                }
        elif ep.group == "tgzr.edge.actions":
            package = ep.load()
            for a in package.actions:
                key, value = action(a, package.name)
                out["actions"][key] = value
            continue
        elif ep.group == "tgzr.edge.services":
            package = ep.load()
            provisions, requires = package.provisions(), package.requires
        else:
            continue
        for provision in provisions:
            out["provides"][cid(provision.contract)] = title(provision.contract)
        for c in requires:
            out["requires"][cid(c)] = title(c)
    return out
"""

EMPTY_FACTS: dict[str, dict] = {"provides": {}, "requires": {}, "actions": {}, "action_contexts": {}}


def code_facts(distribution: str) -> dict[str, dict]:
    """What the apps, action packages and service packages of ``distribution`` declare (services,
    actions, action contexts), imported in this process."""
    namespace: dict[str, object] = {}
    exec(_CODE_SCRIPT, namespace)  # noqa: S102 - our own code, shared with project_facts
    return namespace["facts"](distribution)  # type: ignore[operator]


def _project_name(project: Path) -> str:
    return str(_pyproject(project).get("project", {}).get("name", ""))


def _has_code(project: Path) -> bool:
    eps = _pyproject(project).get("project", {}).get("entry-points", {})
    return any(group in eps for group in CODE_GROUPS)


def project_facts(project: Path) -> dict[str, dict]:
    """:func:`code_facts` in the project's own environment (``uv run``): the apps import there."""
    name = _project_name(project)
    script = _CODE_SCRIPT + f"\nimport json\nprint(json.dumps(facts({name!r})))\n"
    res = subprocess.run(  # noqa: S603
        [uv_executable(), "run", "--project", str(project), "python", "-c", script],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise HubDataError(
            f"cannot import the apps and packages of {name} in its environment:\n{res.stderr.strip()[-2000:]}"
        )
    return json.loads(res.stdout.strip().splitlines()[-1])


def sync_hub_data(project: Path, folder: Path | None = None) -> tuple[Path, dict[str, dict]]:
    """Write what the code declares into the package's tgzr_hub_data.toml: ``[services]``,
    ``[actions]`` and ``[action_contexts]``, keeping the titles already there (the publisher may
    reword them); remove what the code no longer declares. Returns the file and the facts."""
    import tomlkit

    folder = folder if folder is not None else package_dir(project)
    path = folder / HUB_DATA_FILE
    if not path.is_file():
        raise HubDataError(f"{path} does not exist: run 'tgzr.tools.devops hub-data init' first")
    found = {**EMPTY_FACTS, **(project_facts(project) if _has_code(project) else {})}
    doc = tomlkit.parse(path.read_text(encoding="utf-8"))

    old: dict = dict(doc.get("services", {}))  # type: ignore[arg-type]
    services = tomlkit.table()
    for side in ("provides", "requires"):
        before = dict(old.get(side, {}))
        if found[side]:
            table = tomlkit.table()
            for contract in sorted(found[side]):
                table[contract] = str(before.get(contract) or found[side][contract])
            services[side] = table
    _replace(doc, "services", services)

    old = dict(doc.get("actions", {}))  # type: ignore[arg-type]
    actions = tomlkit.table(is_super_table=True)
    for key in sorted(found["actions"]):
        a = found["actions"][key]
        table = tomlkit.table()
        table["title"] = str(dict(old.get(key, {})).get("title") or a["title"])
        table["contexts"] = list(a["contexts"])
        actions[key] = table
    _replace(doc, "actions", actions)

    old = dict(doc.get("action_contexts", {}))  # type: ignore[arg-type]
    contexts = tomlkit.table(is_super_table=True)
    for key in sorted(found["action_contexts"]):
        c = found["action_contexts"][key]
        table = tomlkit.table()
        title = str(dict(old.get(key, {})).get("title") or c["title"])
        if title:
            table["title"] = title
        table["kind"], table["item"], table["selection"] = c["kind"], c["item"], c["selection"]
        contexts[key] = table
    _replace(doc, "action_contexts", contexts)

    path.write_text(tomlkit.dumps(doc), encoding="utf-8")
    return path, found


def _replace(doc, key: str, table) -> None:
    if key in doc:
        del doc[key]
    if table:
        doc[key] = table


class HubDataError(Exception):
    pass


def _pyproject(project: Path) -> dict:
    path = project / "pyproject.toml"
    if not path.is_file():
        raise HubDataError(f"{project} has no pyproject.toml: run this in your project folder, or give --project-dir")
    return tomllib.loads(path.read_text(encoding="utf-8"))


def package_dir(project: Path) -> Path:
    """The folder of the module the project's first tgzr entry point names."""
    data = _pyproject(project)
    eps = data.get("project", {}).get("entry-points", {})
    for group in KIND_GROUPS:
        for value in eps.get(group, {}).values():
            module = value.split(":", 1)[0].strip()
            for root in (project / "src", project):
                folder = root.joinpath(*module.split("."))
                if (folder / "__init__.py").is_file():
                    return folder
                if folder.with_suffix(".py").is_file():
                    return folder.parent
    raise HubDataError(
        "no app or branding entry point in pyproject.toml (groups: " + ", ".join(KIND_GROUPS) + "): "
        "give the package folder with --package-dir"
    )


_TEMPLATE = '''# What the hub shows for this package (spec D70). Every field is optional:
# remove a line to fall back to the package metadata (README, pyproject).
# Check the result with: tgzr.tools.devops hub-data check

title = {title}
tagline = {tagline}
# publisher = "Your studio"
# icon = "hub_assets/icon.png"          # square, png/jpg/webp/svg/gif, 512 KB max
# screenshots = ["hub_assets/main.png"] # 4 MB max each
topics = ["other"]                      # among: {topics}
provides = [
    # "A page to ...",
    # "A widget for the home screen that ...",
]
# description = """Markdown shown under About (default: the README)."""
# Org modules some pages need (module namespaces and module versions, V3-D40): the hub
# warns when the user's org lacks one; guard those pages with app.modules_available().
# org_modules = ["tasks>=1.0"]

# An org module's namespace (V3-D42), when its entry point name is another word.
# namespace = "tasks"

# Permissions the pages need, and why, in words for users (information only).
# [permissions]
# "tasks:write" = "Assign tasks to people"

[links]
# website = "https://..."
# documentation = "https://..."
# help = "https://..."
# report_problem = "https://..."
# community = "https://..."
# changelog = "https://..."
'''


def _toml_str(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def init_hub_data(project: Path, folder: Path | None = None, *, force: bool = False) -> Path:
    data = _pyproject(project)
    folder = folder if folder is not None else package_dir(project)
    path = folder / HUB_DATA_FILE
    if path.exists() and not force:
        raise HubDataError(f"{path} exists: edit it, or give --force to start again")
    meta = data.get("project", {})
    path.write_text(
        _TEMPLATE.format(
            title=_toml_str(humanize(meta.get("name", folder.name))),
            tagline=_toml_str(meta.get("description", "")),
            topics=", ".join(TOPICS),
        ),
        encoding="utf-8",
    )
    (folder / "hub_assets").mkdir(exist_ok=True)
    return path


def build_wheel(project: Path, out_dir: Path) -> Path:
    res = subprocess.run(  # noqa: S603
        [uv_executable(), "build", "--wheel", "--out-dir", str(out_dir), str(project)],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise HubDataError(f"uv build failed:\n{res.stderr.strip()}")
    wheels = sorted(out_dir.glob("*.whl"))
    if not wheels:
        raise HubDataError("uv build made no wheel")
    return wheels[-1]


@dataclass
class HubReport:
    entry: CatalogEntry
    sources: dict[str, str]  # field -> "hub data" or "fallback"
    problems: list[str] = field(default_factory=list)  # the hub shows less than intended
    notes: list[str] = field(default_factory=list)  # fine, but worth knowing

    def lines(self) -> list[str]:
        e = self.entry
        out = [f"{e.distribution} {e.version}"]
        if e.deprecated:
            out.append(f"  DEPRECATED   {e.deprecated}")
        rows = [
            ("title", e.title),
            ("tagline", e.tagline),
            ("publisher", e.publisher or "(none)"),
            ("icon", e.icon or "(a tile with the initials " + e.initials + ")"),
            ("screenshots", ", ".join(e.screenshots) or "(none)"),
            ("topics", ", ".join(TOPICS.get(t, t) for t in e.topics)),
            ("provides", "; ".join(e.provides) or "(from the kinds)"),
            ("org modules", ", ".join(e.org_modules) or "(none)"),
            ("permissions", "; ".join(f"{p} ({why})" for p, why in e.permissions.items()) or "(none)"),
            ("description", (e.description.splitlines() or ["(none)"])[0][:70] + " ..."),
        ]
        for name, value in rows:
            out.append(f"  {name:12} {value}   [{self.sources.get(name, 'fallback')}]")
        for name, url in e.links.model_dump(exclude_none=True).items():
            out.append(f"  link {name:7} {url}")
        out.append(f"  kinds        {', '.join(k.value for k in e.kinds) or '(none)'}")
        for side, services in (("provides", e.services_provided), ("needs", e.services_required)):
            for contract, title in services.items():
                out.append(f"  {side:12} service {title} ({contract})")
        for key, a in e.actions.items():
            out.append(f"  action       {a.title} ({key}) in {', '.join(a.contexts)}")
        for key, c in e.action_contexts.items():
            out.append(f"  offers       {c.title or key} ({key}, {c.kind}) to other packages' actions")
        if e.namespace:
            out.append(f"  namespace    {e.namespace}")
        if not e.installable and e.is_product:
            out.append("  (advertised by the hub, not installed from it: V3-D42)")
        out += [f"PROBLEM: {p}" for p in self.problems]
        out += [f"note: {n}" for n in self.notes]
        return out


def check_wheel(wheel: Path) -> HubReport:
    info = read_wheel(wheel.read_bytes())
    entry = build_entry(info, key="check", assets_prefix="")
    hub = info.hub_data
    given = set(hub.model_dump(exclude_defaults=True)) if hub is not None else set()
    if hub is not None and hub.description_file:
        given.add("description")
    sources = {
        name: ("hub data" if name in given else "fallback")
        for name in ("title", "tagline", "publisher", "icon", "screenshots", "topics", "provides", "description")
    }
    sources["org modules"] = sources["permissions"] = "hub data"  # no fallback
    report = HubReport(entry, sources)
    if info.hub_data_error:
        report.problems.extend(info.hub_data_error.split("; "))
    if not entry.is_product:
        report.problems.append(
            "no app or branding entry point, or hub data missing for an org module, a reactor or an extension: "
            "the hub does not list this package"
        )
    if hub is None:
        report.notes.append(
            f"no {HUB_DATA_FILE} in the wheel: every field is a fallback (tgzr.tools.devops hub-data init writes one)"
        )
    else:
        if not hub.icon:
            report.notes.append("no icon: the hub shows a tile with the initials")
        if not entry.publisher:
            report.notes.append("no publisher (hub data, or authors in pyproject)")
    return report


def check_project(project: Path) -> HubReport:
    with tempfile.TemporaryDirectory() as tmp:
        report = check_wheel(build_wheel(project, Path(tmp)))
    if _has_code(project):
        try:
            code = project_facts(project)
        except HubDataError as e:
            report.notes.append(f"services and actions not compared with the code: {e}")
        else:
            report.problems.extend(code_differences(code, report.entry))
    return report


def code_differences(code: dict[str, dict], entry: CatalogEntry) -> list[str]:
    """What the hub data says about services, actions and action contexts and the code does not
    (V3-D43, V3-D59). Titles are the publisher's: only ids, an action's contexts and a context's
    kind, item and selection are compared."""
    code = {**EMPTY_FACTS, **code}
    sync = ": run 'tgzr.tools.devops hub-data sync'"
    out = []
    for side, declared in (("provides", entry.services_provided), ("requires", entry.services_required)):
        missing, extra = set(code[side]) - set(declared), set(declared) - set(code[side])
        if missing or extra:
            out.append(
                f"the hub data's services {side} do not match the code (missing: {sorted(missing)}, "
                f"not in the code: {sorted(extra)})" + sync
            )
    for what, declared, same in (
        ("actions", entry.actions, lambda c, d: list(c["contexts"]) == d.contexts),
        (
            "action contexts",
            entry.action_contexts,
            lambda c, d: (c["kind"], c["item"], c["selection"]) == (d.kind, d.item, d.selection),
        ),
    ):
        found = code[what.replace(" ", "_")]
        missing, extra = set(found) - set(declared), set(declared) - set(found)
        changed = sorted(k for k in set(found) & set(declared) if not same(found[k], declared[k]))
        if missing or extra or changed:
            out.append(
                f"the hub data's {what} do not match the code (missing: {sorted(missing)}, "
                f"not in the code: {sorted(extra)}, changed: {changed})" + sync
            )
    return out

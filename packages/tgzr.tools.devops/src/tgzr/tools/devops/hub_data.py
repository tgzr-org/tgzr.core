"""The hub data of a package: what the hub shows for it (D70).

* :func:`init_hub_data` writes a ``tgzr_hub_data.toml`` next to the package's
  ``__init__.py`` (the module its first tgzr entry point names), prefilled
  from ``pyproject.toml``.
* :func:`check_wheel` reads a built wheel exactly as the hub does and gives
  the store page's fields, where each one comes from, and the problems.
* :func:`sync_hub_data` writes the apps' client services (D65) into the hub
  data from the code (V3-D43): it imports the apps in the project's own
  environment (``uv run``), which the hub never does. :func:`check_project`
  fails when the hub data no longer matches the code.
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
    "code_services",
    "init_hub_data",
    "package_dir",
    "project_services",
    "sync_hub_data",
]

# Run in the project's environment (``uv run``) or in this process: the apps' services as
# {"provides": {contract: title}, "requires": {...}}. Self-contained: the project's environment
# has the client and the apps, not tgzr.tools.devops.
_SERVICES_SCRIPT = """
def services(distribution):
    from importlib import metadata

    def title(contract):
        doc = (contract.__doc__ or "").strip().splitlines()
        return (doc[0].strip().rstrip(".") if doc and doc[0].strip() else contract.__qualname__)

    out = {"provides": {}, "requires": {}}
    for ep in metadata.distribution(distribution).entry_points:
        if ep.group != "tgzr.edge.nice_client.plugins":
            continue
        app = ep.load()().get_app()
        for provision in app.provisions:
            c = provision.contract
            out["provides"][c.__module__ + "." + c.__qualname__] = title(c)
        for c in app.requirements:
            out["requires"][c.__module__ + "." + c.__qualname__] = title(c)
    return out
"""


def code_services(distribution: str) -> dict[str, dict[str, str]]:
    """The services the apps of ``distribution`` provide and require, imported in this process."""
    namespace: dict[str, object] = {}
    exec(_SERVICES_SCRIPT, namespace)  # noqa: S102 - our own code, shared with project_services
    return namespace["services"](distribution)  # type: ignore[operator]


def _project_name(project: Path) -> str:
    return str(_pyproject(project).get("project", {}).get("name", ""))


def _has_apps(project: Path) -> bool:
    return "tgzr.edge.nice_client.plugins" in _pyproject(project).get("project", {}).get("entry-points", {})


def project_services(project: Path) -> dict[str, dict[str, str]]:
    """:func:`code_services` in the project's own environment (``uv run``): the apps import there."""
    name = _project_name(project)
    script = _SERVICES_SCRIPT + f"\nimport json\nprint(json.dumps(services({name!r})))\n"
    res = subprocess.run(  # noqa: S603
        [uv_executable(), "run", "--project", str(project), "python", "-c", script],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise HubDataError(f"cannot import the apps of {name} in its environment:\n{res.stderr.strip()[-2000:]}")
    return json.loads(res.stdout.strip().splitlines()[-1])


def sync_hub_data(project: Path, folder: Path | None = None) -> tuple[Path, dict[str, dict[str, str]]]:
    """Write the apps' services into the package's tgzr_hub_data.toml (``[services]``), keeping
    the titles already there (the publisher may reword them); remove the services no app
    declares any more. Returns the file and the services."""
    import tomlkit

    folder = folder if folder is not None else package_dir(project)
    path = folder / HUB_DATA_FILE
    if not path.is_file():
        raise HubDataError(f"{path} does not exist: run 'tgzr.tools.devops hub-data init' first")
    found = project_services(project) if _has_apps(project) else {"provides": {}, "requires": {}}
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
    if "services" in doc:
        del doc["services"]
    if services:
        doc["services"] = services
    path.write_text(tomlkit.dumps(doc), encoding="utf-8")
    return path, found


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
        report.problems.append("no app or branding entry point: the hub does not list this package")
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
    if _has_apps(project):
        try:
            code = project_services(project)
        except HubDataError as e:
            report.notes.append(f"services not compared with the code: {e}")
        else:
            report.problems.extend(services_differences(code, report.entry))
    return report


def services_differences(code: dict[str, dict[str, str]], entry: CatalogEntry) -> list[str]:
    """What the hub data says about services and the code does not (V3-D43)."""
    out = []
    for side, declared in (("provides", entry.services_provided), ("requires", entry.services_required)):
        missing, extra = set(code[side]) - set(declared), set(declared) - set(code[side])
        if missing or extra:
            out.append(
                f"the hub data's services {side} do not match the code (missing: {sorted(missing)}, "
                f"not in the code: {sorted(extra)}): run 'tgzr.tools.devops hub-data sync'"
            )
    return out

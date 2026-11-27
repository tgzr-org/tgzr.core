"""The hub data of a package: what the hub shows for it (D70).

* :func:`init_hub_data` writes a ``tgzr_hub_data.toml`` next to the package's
  ``__init__.py`` (the module its first tgzr entry point names), prefilled
  from ``pyproject.toml``.
* :func:`check_wheel` reads a built wheel exactly as the hub does and gives
  the store page's fields, where each one comes from, and the problems.
"""

from __future__ import annotations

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

__all__ = ["HubDataError", "HubReport", "build_wheel", "check_wheel", "init_hub_data", "package_dir"]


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
        return check_wheel(build_wheel(project, Path(tmp)))

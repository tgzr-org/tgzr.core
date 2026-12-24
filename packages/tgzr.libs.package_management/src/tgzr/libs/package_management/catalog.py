"""A catalog of the products on package indexes, for the hub (D70).

A **product** is a distribution a user can pick: an app for the client
(``tgzr.edge.nice_client.plugins``) or a look and feel
(``tgzr.libs.nice.branding``). Libraries are not products: they come in as
dependencies.

Every field of a product's store page comes from its wheel, never from the
network beyond the index (no homepage, favicon or remote image is fetched):

1. ``tgzr_hub_data.toml`` (:data:`HUB_DATA_FILE`), written by the publisher
   next to the package's ``__init__.py``: :class:`HubData`. Its image paths
   are relative to the file and shipped in the wheel.
2. Missing fields fall back to the package metadata (pyproject): the title
   to the README's first header unless it is the package name (else the
   name made readable), the tagline to the summary (``description`` in
   pyproject), the description to the README (the part between
   ``<!-- hub:start -->`` and ``<!-- hub:end -->`` when marked), the
   publisher to the author or maintainer, the links to ``project_urls``
   with known labels.

:class:`Catalog` crawls indexes into a disk cache. A wheel is read once: its
entry is kept under its sha256, so only new releases are downloaded. devpi
stages list their own projects (not their bases'); other indexes are read
through their simple API root, refused when it lists more than
:data:`MAX_PROJECTS` (pypi.org is not a publisher's index).
"""

from __future__ import annotations

import configparser
import email.parser
import enum
import hashlib
import io
import json
import posixpath
import re
import threading
import time
import zipfile
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from importlib.metadata import Distribution
from pathlib import Path

import httpx
from packaging.utils import canonicalize_name
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from tgzr.libs.package_management.index import JSON_ACCEPT, IndexFile, IndexUnavailable, index_files
from tgzr.libs.package_management.org_modules import NAMESPACE_RE, check_permission, parse_module_spec

__all__ = [
    "ASSET_TYPES",
    "HUB_DATA_FILE",
    "KIND_GROUPS",
    "LINK_LABELS",
    "MAX_ICON_BYTES",
    "MAX_SCREENSHOT_BYTES",
    "PRODUCT_KINDS",
    "READER_VERSION",
    "INSTALLABLE_KINDS",
    "ProjectList",
    "TOPICS",
    "Catalog",
    "CatalogEntry",
    "HubData",
    "HubAction",
    "HubActionContext",
    "HubServices",
    "HubDataError",
    "HubLinks",
    "IndexStatus",
    "Kind",
    "RefreshReport",
    "WheelInfo",
    "build_entry",
    "humanize",
    "list_projects",
    "parse_hub_data",
    "read_distribution",
    "read_wheel",
]

HUB_DATA_FILE = "tgzr_hub_data.toml"

# Topic id -> what the user reads. A product without topics is in "other".
TOPICS: dict[str, str] = {
    "communication": "Communication",
    "planning": "Planning & tracking",
    "review": "Review",
    "assets": "Assets",
    "production": "Production",
    "rendering": "Rendering",
    "productivity": "Productivity",
    "customization": "Customization",
    "developer": "Developer tools",
    "examples": "Examples & learning",
    "other": "Other",
}

ASSET_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
}
MAX_ICON_BYTES = 512 * 1024
MAX_SCREENSHOT_BYTES = 4 * 1024 * 1024
MAX_WHEEL_BYTES = 50 * 1024 * 1024  # bigger wheels are not read (not products we can show)
MAX_PROJECTS = 500  # an index read through its simple root and listing more is refused
MAX_LISTING_BYTES = 2 * 1024 * 1024  # a bigger simple root is refused without reading it all
# The catalog's reader: bump it whenever reading a wheel changes (a new hub data field, a new kind).
# An entry read by an older reader is read again (another org's older hub may have read it first:
# the cache is shared by every client of the home, and a release is otherwise read once).
READER_VERSION = 4  # 2: services; 3: actions, action contexts, extensions (V3-D59); 4: deprecated


class Kind(enum.StrEnum):
    APP = "app"
    LOOK_AND_FEEL = "look_and_feel"
    ORG_MODULE = "org_module"
    REACTOR = "reactor"  # V3-D42
    EXTENSION = "extension"  # V3-D59: actions or services without an app
    SKILL = "skill"


KIND_GROUPS: dict[str, Kind] = {
    "tgzr.edge.nice_client.plugins": Kind.APP,
    "tgzr.libs.nice.branding": Kind.LOOK_AND_FEEL,
    "tgzr.libs.nice.themes": Kind.LOOK_AND_FEEL,  # V3-D41
    "tgzr.orgs.modules": Kind.ORG_MODULE,
    "tgzr.orgs.reactors": Kind.REACTOR,  # V3-D42: a reactor's entry function
    "tgzr.agent_skills": Kind.SKILL,
    "tgzr.edge.actions": Kind.EXTENSION,  # V3-D58: an action package
    "tgzr.edge.services": Kind.EXTENSION,  # V3-D48: a service package
}
# What the hub lists (V3-D42: org modules and reactors are advertised, not installed) ...
PRODUCT_KINDS = frozenset({Kind.APP, Kind.LOOK_AND_FEEL, Kind.ORG_MODULE, Kind.REACTOR, Kind.EXTENSION})
# ... and what it installs on the desktop (an extension only when listed: V3-D59).
INSTALLABLE_KINDS = frozenset({Kind.APP, Kind.LOOK_AND_FEEL, Kind.EXTENSION})

# A ``project_urls`` label, lowercased without punctuation -> a HubLinks field.
LINK_LABELS: dict[str, str] = {
    "homepage": "website",
    "home": "website",
    "website": "website",
    "documentation": "documentation",
    "docs": "documentation",
    "doc": "documentation",
    "help": "help",
    "support": "help",
    "faq": "help",
    "issues": "report_problem",
    "issuetracker": "report_problem",
    "bugtracker": "report_problem",
    "bugs": "report_problem",
    "tracker": "report_problem",
    "bugreports": "report_problem",
    "community": "community",
    "forum": "community",
    "chat": "community",
    "discussions": "community",
    "discord": "community",
    "slack": "community",
    "changelog": "changelog",
    "changes": "changelog",
    "releasenotes": "changelog",
    "history": "changelog",
    "source": "source",
    "sourcecode": "source",
    "repository": "source",
    "code": "source",
    "github": "source",
}


class HubDataError(ValueError):
    """A ``tgzr_hub_data.toml`` that cannot be used; the message says why."""


def _check_url(value: str | None) -> str | None:
    if value is not None and not re.match(r"^https?://\S+$", value):
        raise ValueError(f"{value!r} is not an http(s) URL")
    return value


class HubLinks(BaseModel):
    """Where to go from the store page. Every link is an http(s) URL."""

    model_config = ConfigDict(extra="forbid")

    website: str | None = None
    documentation: str | None = None
    help: str | None = None
    report_problem: str | None = None
    community: str | None = None
    changelog: str | None = None
    source: str | None = None

    _urls = field_validator("*")(classmethod(lambda cls, v: _check_url(v)))

    def merged(self, fallback: HubLinks) -> HubLinks:
        return HubLinks(**{k: getattr(self, k) or getattr(fallback, k) for k in HubLinks.model_fields})


SERVICE_ID = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)+$")


class HubServices(BaseModel):
    """An app's client services (D65), as ``tgzr.tools.devops hub-data sync`` writes them from
    its code: the contract (``module.Class``) -> a title for users."""

    model_config = ConfigDict(extra="forbid")

    provides: dict[str, str] = Field(default_factory=dict, description="Contracts the app implements")
    requires: dict[str, str] = Field(default_factory=dict, description="Contracts the app needs")

    @field_validator("provides", "requires")
    @classmethod
    def _ids(cls, value: dict[str, str]) -> dict[str, str]:
        bad = [k for k in value if not SERVICE_ID.match(k)]
        if bad:
            raise ValueError(f"not service contracts (module.Class): {bad}")
        return value


ACTION_ID = re.compile(r"^[a-z][a-z0-9_-]*\.[a-z][a-z0-9_-]*$")  # <app or package>.<name>
CONTEXT_PATTERN = re.compile(r"^[a-z0-9_*?\[\]-]+(\.[a-z0-9_*?\[\]-]+)?$")  # a name or a glob


class HubAction(BaseModel):
    """An action a package adds to other apps (V3-D58), as ``hub-data sync`` writes it."""

    model_config = ConfigDict(extra="forbid")

    title: str
    contexts: list[str] = Field(default_factory=list, description="Context names or globs: 'entity_browser.*'")

    @field_validator("contexts")
    @classmethod
    def _patterns(cls, value: list[str]) -> list[str]:
        bad = [c for c in value if not CONTEXT_PATTERN.match(c)]
        if bad:
            raise ValueError(f"not action context names or globs: {bad}")
        return value


class HubActionContext(BaseModel):
    """A place an app offers to other packages' actions (V3-D58)."""

    model_config = ConfigDict(extra="forbid")

    title: str = ""
    kind: str = "toolbar"
    item: str = ""  # the item's type, e.g. 'EntityRef' ('' for none)
    selection: str = "none"


def _check_action_ids(value: dict, what: str) -> dict:
    bad = [k for k in value if not ACTION_ID.match(k)]
    if bad:
        raise ValueError(f"not {what} (<app or package>.<name>): {bad}")
    return value


class HubData(BaseModel):
    """The publisher's ``tgzr_hub_data.toml``: every field is optional."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, description="The name users see, e.g. 'Notes'")
    tagline: str | None = Field(default=None, description="One short sentence under the title")
    description: str | None = Field(default=None, description="Markdown shown on the store page")
    description_file: str | None = Field(
        default=None, description="A markdown file next to this one, instead of description"
    )
    publisher: str | None = Field(default=None, description="Who makes it, as users should read it")
    icon: str | None = Field(default=None, description="A square image next to this file (png, jpg, webp, svg)")
    screenshots: list[str] = Field(default_factory=list, description="Images next to this file, in order")
    topics: list[str] = Field(default_factory=list, description=f"Among: {', '.join(TOPICS)}")
    provides: list[str] = Field(default_factory=list, description="What it adds, in plain words")
    org_modules: list[str] = Field(
        default_factory=list, description="Org modules some pages need (module versions), e.g. 'tasks>=1.0'"
    )
    namespace: str | None = Field(
        default=None, description="An org module's namespace, e.g. 'tasks' (default: its entry point name)"
    )
    services: HubServices = Field(
        default_factory=HubServices, description="Written by `tgzr.tools.devops hub-data sync` from the code"
    )
    actions: dict[str, HubAction] = Field(
        default_factory=dict, description="Written by `tgzr.tools.devops hub-data sync` from the code"
    )
    action_contexts: dict[str, HubActionContext] = Field(
        default_factory=dict, description="Written by `tgzr.tools.devops hub-data sync` from the code"
    )
    permissions: dict[str, str] = Field(
        default_factory=dict,
        description="Permissions its pages need, and why in plain words: 'tasks:write' = 'Assign tasks'",
    )
    links: HubLinks = Field(default_factory=HubLinks)
    deprecated: str | None = Field(
        default=None,
        description="Set when it should no longer be installed: why, and what to use instead "
        "('Replaced by Native Apps: install the native_apps module')",
    )

    @field_validator("deprecated")
    @classmethod
    def _deprecation_says_why(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("deprecated: say why, and what to use instead (or leave it out)")
        return value.strip() if value is not None else None

    @field_validator("actions")
    @classmethod
    def _action_ids(cls, value: dict) -> dict:
        return _check_action_ids(value, "action ids")

    @field_validator("action_contexts")
    @classmethod
    def _context_names(cls, value: dict) -> dict:
        return _check_action_ids(value, "action context names")

    @field_validator("topics")
    @classmethod
    def _known_topics(cls, value: list[str]) -> list[str]:
        unknown = [t for t in value if t not in TOPICS]
        if unknown:
            raise ValueError(f"unknown topics {unknown}: use {', '.join(TOPICS)}")
        return value

    @field_validator("org_modules")
    @classmethod
    def _module_specs(cls, value: list[str]) -> list[str]:
        for spec in value:
            parse_module_spec(spec)
        return value

    @field_validator("namespace")
    @classmethod
    def _namespace(cls, value: str | None) -> str | None:
        if value is not None and not NAMESPACE_RE.match(value):
            raise ValueError(f"{value!r} is not a module namespace (lowercase letters, digits and '_')")
        return value

    @field_validator("permissions")
    @classmethod
    def _permissions(cls, value: dict[str, str]) -> dict[str, str]:
        for name in value:
            check_permission(name)
        return value

    @field_validator("icon", "description_file")
    @classmethod
    def _relative(cls, value: str | None) -> str | None:
        if value is not None:
            _check_relative(value)
        return value

    @field_validator("screenshots")
    @classmethod
    def _relatives(cls, value: list[str]) -> list[str]:
        for v in value:
            _check_relative(v)
        return value

    def asset_paths(self) -> list[str]:
        return [p for p in (self.icon, *self.screenshots) if p]


def _check_relative(path: str) -> None:
    norm = posixpath.normpath(path)
    if path.startswith("/") or norm.startswith("..") or "://" in path:
        raise ValueError(f"{path!r} must be a path relative to {HUB_DATA_FILE}, inside the package")


def parse_hub_data(text: str) -> HubData:
    """Raises :class:`HubDataError` with every problem."""
    import tomllib

    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise HubDataError(f"{HUB_DATA_FILE} is not valid TOML: {e}") from e
    try:
        return HubData.model_validate(data)
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(str(p) for p in err['loc']) or 'file'}: {err['msg']}" for err in e.errors())
        raise HubDataError(f"{HUB_DATA_FILE}: {problems}") from e


# -- reading a wheel or an installed distribution -----------------------------------------


@dataclass
class WheelInfo:
    """What a wheel says about itself: core metadata, entry points, hub data."""

    metadata: dict[str, list[str]]  # header -> values; "description" holds the README
    entry_points: dict[str, dict[str, str]]  # group -> name -> value
    hub_data: HubData | None = None
    hub_data_error: str = ""
    assets: dict[str, bytes] = field(default_factory=dict)  # path relative to the hub data file -> content
    description_text: str = ""  # description_file's content

    def first(self, key: str) -> str:
        values = self.metadata.get(key.lower(), [])
        return values[0].strip() if values else ""

    @property
    def name(self) -> str:
        return self.first("name")

    @property
    def version(self) -> str:
        return self.first("version")


def _parse_metadata(text: str) -> dict[str, list[str]]:
    msg = email.parser.Parser().parsestr(text)
    out: dict[str, list[str]] = {}
    for key, value in msg.items():
        out.setdefault(key.lower(), []).append(str(value))
    body = msg.get_payload()
    if isinstance(body, str) and body.strip():
        out["description"] = [body]
    return out


def _parse_entry_points(text: str) -> dict[str, dict[str, str]]:
    parser = configparser.ConfigParser(delimiters=("=",), interpolation=None)
    parser.optionxform = str  # type: ignore[assignment,method-assign]
    try:
        parser.read_string(text)
    except configparser.Error:
        return {}
    return {group: dict(parser[group]) for group in parser.sections()}


def _read_hub(info: WheelInfo, text: str, read: Callable[[str], bytes | None]) -> None:
    """Fill ``info`` from the hub data file's ``text``; ``read(relative)``
    gives a file next to it, or None."""
    try:
        hub = parse_hub_data(text)
    except HubDataError as e:
        info.hub_data_error = str(e)
        return
    problems = []
    for rel in hub.asset_paths():
        if posixpath.splitext(rel)[1].lower() not in ASSET_TYPES:
            problems.append(f"{rel}: use one of {', '.join(sorted(ASSET_TYPES))}")
            continue
        data = read(rel)
        if data is None:
            problems.append(f"{rel} is not in the package")
            continue
        limit = MAX_ICON_BYTES if rel == hub.icon else MAX_SCREENSHOT_BYTES
        if len(data) > limit:
            problems.append(f"{rel} is {len(data) // 1024} KB, more than {limit // 1024} KB")
            continue
        info.assets[rel] = data
    if hub.description_file:
        data = read(hub.description_file)
        if data is None:
            problems.append(f"{hub.description_file} is not in the package")
        else:
            info.description_text = data.decode("utf-8", errors="replace")
    info.hub_data = hub
    info.hub_data_error = "; ".join(problems)


def read_wheel(data: bytes) -> WheelInfo:
    """Read a wheel's metadata, entry points and hub data (no code runs)."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        dist_info = sorted({n.split("/", 1)[0] for n in names if n.split("/", 1)[0].endswith(".dist-info")})
        if not dist_info:
            raise ValueError("not a wheel: no .dist-info folder")
        meta_dir = dist_info[0]
        info = WheelInfo(
            _parse_metadata(z.read(f"{meta_dir}/METADATA").decode("utf-8", errors="replace")),
            _parse_entry_points(z.read(f"{meta_dir}/entry_points.txt").decode("utf-8", errors="replace"))
            if f"{meta_dir}/entry_points.txt" in names
            else {},
        )
        hubs = [n for n in names if posixpath.basename(n) == HUB_DATA_FILE and not n.startswith(meta_dir)]
        if len(hubs) > 1:
            info.hub_data_error = f"several {HUB_DATA_FILE} in the package: {', '.join(hubs)}"
        elif hubs:
            folder = posixpath.dirname(hubs[0])
            available = set(names)

            def read(rel: str) -> bytes | None:
                path = posixpath.normpath(posixpath.join(folder, rel))
                return z.read(path) if path in available else None

            _read_hub(info, z.read(hubs[0]).decode("utf-8", errors="replace"), read)
    return info


def read_distribution(dist: Distribution) -> WheelInfo:
    """The same for an installed distribution. An editable install's hub
    data is found next to the modules its entry points name."""
    meta = dist.read_text("METADATA") or dist.read_text("PKG-INFO") or ""
    info = WheelInfo(_parse_metadata(meta), _parse_entry_points(dist.read_text("entry_points.txt") or ""))
    hub_path: Path | None = None
    for f in dist.files or ():
        if f.name == HUB_DATA_FILE and ".dist-info" not in str(f):
            hub_path = Path(str(dist.locate_file(f)))
            break
    if hub_path is None or not hub_path.is_file():
        hub_path = _hub_next_to_entry_points(info)
    if hub_path is not None:
        folder = hub_path.parent

        def read(rel: str) -> bytes | None:
            path = (folder / rel).resolve()
            return path.read_bytes() if path.is_file() and folder.resolve() in path.parents else None

        _read_hub(info, hub_path.read_text(encoding="utf-8", errors="replace"), read)
    return info


def _hub_next_to_entry_points(info: WheelInfo) -> Path | None:
    import importlib.util

    for group in KIND_GROUPS:
        for value in info.entry_points.get(group, {}).values():
            module = value.split(":", 1)[0].strip()
            try:
                spec = importlib.util.find_spec(module)
            except (ImportError, ValueError):
                continue
            if spec is None or not spec.origin:
                continue
            candidate = Path(spec.origin).parent / HUB_DATA_FILE
            if candidate.is_file():
                return candidate
    return None


# -- the entry: hub data merged with its fallbacks ----------------------------------------


class CatalogEntry(BaseModel):
    """A distribution as the hub shows it (every fallback applied)."""

    name: str  # canonical
    distribution: str  # as published
    version: str
    key: str  # the wheel's sha256 (or the installed distribution's id): its cache key
    index_url: str = ""  # "" for an installed distribution
    kinds: list[Kind] = Field(default_factory=list)
    apps: list[str] = Field(default_factory=list)  # entry point names in the apps group
    namespace: str = ""  # an org module's namespace (hub data, else its entry point name)
    commands: list[str] = Field(default_factory=list)  # console scripts (a reactor's run command)
    extras: list[str] = Field(default_factory=list)  # Provides-Extra (an org module's [org])
    services_provided: dict[str, str] = Field(default_factory=dict)  # contract -> title (D65)
    services_required: dict[str, str] = Field(default_factory=dict)
    actions: dict[str, HubAction] = Field(default_factory=dict)  # full id -> title, contexts (V3-D58)
    action_contexts: dict[str, HubActionContext] = Field(default_factory=dict)  # full name -> ...
    title: str
    tagline: str = ""
    description: str = ""
    publisher: str = ""
    icon: str | None = None  # an asset path relative to the catalog's assets folder
    screenshots: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=lambda: ["other"])
    provides: list[str] = Field(default_factory=list)
    org_modules: list[str] = Field(default_factory=list)  # V3-D40: module specs some pages need
    permissions: dict[str, str] = Field(default_factory=dict)  # permission -> why
    links: HubLinks = Field(default_factory=HubLinks)
    keywords: list[str] = Field(default_factory=list)
    license: str = ""
    requires_python: str = ""
    has_hub_data: bool = False
    reader: int = 0  # the READER_VERSION that read it (0: before readers were counted)
    problem: str = ""  # why the hub data (or the wheel) could not be fully used
    seen_at: float = 0.0  # when this catalog first read this release
    deprecated: str = ""  # why it should no longer be installed, and what instead ("": it is not)

    @property
    def is_product(self) -> bool:
        """Listed by the hub: an app or a look always; an org module or a reactor only when its
        publisher wrote hub data to advertise it (V3-D42): a library can hold a module as a side
        part (an org module with a service package) without being one."""
        if self.installable:
            return True
        return self.has_hub_data and any(k in PRODUCT_KINDS for k in self.kinds)

    @property
    def installable(self) -> bool:
        """Installed on the desktop from the hub (an app, a look, a listed extension); not an org
        module or a reactor. An extension without hub data is a library's side part (V3-D59)."""
        if Kind.APP in self.kinds or Kind.LOOK_AND_FEEL in self.kinds:
            return True
        return Kind.EXTENSION in self.kinds and self.has_hub_data

    @property
    def initials(self) -> str:
        words = re.findall(r"[A-Za-z0-9]+", self.title)
        return "".join(w[0] for w in words[:2]).upper() or "?"


_H1 = re.compile(r"^\s*#\s+(.+?)\s*#*\s*$", re.MULTILINE)
_SETEXT_H1 = re.compile(r"^\s*(\S.*?)\s*\n=+\s*$", re.MULTILINE)
_HUB_SECTION = re.compile(r"<!--\s*hub:start\s*-->(.*?)<!--\s*hub:end\s*-->", re.DOTALL | re.IGNORECASE)


def humanize(name: str) -> str:
    """``tgzr.edge.nice_apps.example_motd`` -> ``Example Motd``."""
    last = re.split(r"[.]", name.strip())[-1] or name
    words = [w for w in re.split(r"[-_\s]+", last) if w]
    return " ".join(w[:1].upper() + w[1:] for w in words) or name


def _plain(markdown_title: str) -> str:
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", markdown_title)  # links and images: their text
    return re.sub(r"`|\*\*|(?<!\w)[*_]|[*_](?!\w)", "", text).strip()


def _readme_title(readme: str, distribution: str) -> str | None:
    m = _H1.search(readme) or _SETEXT_H1.search(readme)
    if not m:
        return None
    title = _plain(m.group(1))
    if not title or canonicalize_name(title) == canonicalize_name(distribution):
        return None
    if " " not in title and "." in title:  # a dotted name: a package or module name, not a title
        return None
    return title


def _readme_description(readme: str) -> str:
    marked = _HUB_SECTION.findall(readme)
    if marked:
        return "\n\n".join(part.strip() for part in marked)
    text = readme.strip()
    m = re.match(r"\s*#\s+.*(\n|$)", text) or re.match(r"\s*\S.*\n=+\s*(\n|$)", text)
    return text[m.end() :].strip() if m else text  # the title is shown above it


def _person(info: WheelInfo) -> str:
    for key in ("author", "maintainer"):
        if info.first(key):
            return info.first(key)
    for key in ("author-email", "maintainer-email"):
        value = info.first(key)
        names = [p.split("<", 1)[0].strip().strip('"') for p in value.split(",") if "<" in p]
        names = [n for n in names if n]
        if names:
            return ", ".join(names)
    return ""


def _metadata_links(info: WheelInfo) -> HubLinks:
    found: dict[str, str] = {}
    for line in info.metadata.get("project-url", []):
        label, _, url = line.partition(",")
        key = LINK_LABELS.get(re.sub(r"[^a-z0-9]", "", label.lower()))
        url = url.strip()
        if key and key not in found and re.match(r"^https?://\S+$", url):
            found[key] = url
    home = info.first("home-page")
    if "website" not in found and re.match(r"^https?://\S+$", home):
        found["website"] = home
    return HubLinks(**found)


def build_entry(
    info: WheelInfo, *, key: str, index_url: str = "", assets_prefix: str = "", seen_at: float = 0.0
) -> CatalogEntry:
    """Merge the hub data with its fallbacks. Asset paths become
    ``assets_prefix/<relative path>``."""
    hub = info.hub_data or HubData()
    distribution = info.name
    readme = info.first("description")
    kinds = list(dict.fromkeys(kind for group, kind in KIND_GROUPS.items() if info.entry_points.get(group)))
    if Kind.ORG_MODULE in kinds or Kind.REACTOR in kinds:  # its services are for native apps or scripts (V3-D59)
        kinds = [k for k in kinds if k is not Kind.EXTENSION]

    def prefixed(rel):
        return posixpath.join(assets_prefix, rel) if rel in info.assets else None

    keywords = [k.strip() for line in info.metadata.get("keywords", []) for k in re.split(r"[,\s]+", line) if k.strip()]
    return CatalogEntry(
        name=canonicalize_name(distribution),
        distribution=distribution,
        version=info.version,
        key=key,
        index_url=index_url,
        kinds=kinds,
        apps=sorted(info.entry_points.get("tgzr.edge.nice_client.plugins", {})),
        namespace=hub.namespace or next(iter(sorted(info.entry_points.get("tgzr.orgs.modules", {}))), ""),
        commands=sorted(info.entry_points.get("console_scripts", {})),
        extras=sorted({e.strip() for e in info.metadata.get("provides-extra", []) if e.strip()}),
        services_provided=dict(hub.services.provides),
        services_required=dict(hub.services.requires),
        actions=dict(hub.actions),
        action_contexts=dict(hub.action_contexts),
        # No title given: the package name as published ("tgzr.libs.naming"), not its last word
        # ("Core", "Utils" tell users nothing).
        title=hub.title or _readme_title(readme, distribution) or distribution,
        tagline=hub.tagline or info.first("summary"),
        description=hub.description or info.description_text or _readme_description(readme),
        publisher=hub.publisher or _person(info),
        icon=prefixed(hub.icon) if hub.icon else None,
        screenshots=[p for p in (prefixed(s) for s in hub.screenshots) if p],
        topics=hub.topics or ["other"],
        provides=hub.provides,
        org_modules=hub.org_modules,
        permissions=hub.permissions,
        links=hub.links.merged(_metadata_links(info)),
        keywords=keywords,
        license=info.first("license-expression") or (info.first("license") if len(info.first("license")) < 80 else ""),
        requires_python=info.first("requires-python"),
        has_hub_data=info.hub_data is not None,
        reader=READER_VERSION,
        problem=info.hub_data_error,
        seen_at=seen_at,
        deprecated=hub.deprecated or "",
    )


# -- listing an index ---------------------------------------------------------------------


@dataclass(frozen=True)
class ProjectList:
    simple_url: str  # where the project pages are (``<simple_url>/<name>/``)
    names: list[str]  # canonical


def list_projects(index_url: str, http: httpx.Client, *, limit: int = MAX_PROJECTS) -> ProjectList:
    """The projects on an index. A devpi stage gives its own projects (not
    its bases'), its pages under ``+simple``; another index its simple root,
    refused when it lists more than ``limit`` projects (or is bigger than
    :data:`MAX_LISTING_BYTES`): a public index such as pypi.org is not a
    publisher's. Raises :class:`IndexUnavailable`."""
    base = index_url.rstrip("/")
    stage = base.removesuffix("/+simple")
    too_many = f"{index_url}: lists more than {limit} projects, not a publisher's index (a devpi stage lists its own)"
    try:
        r = http.get(stage, headers={"Accept": "application/json"}, follow_redirects=True)
        if r.status_code == 200 and "json" in r.headers.get("content-type", ""):
            result = r.json().get("result")
            if isinstance(result, dict) and result.get("type") == "stage":
                names = sorted({str(canonicalize_name(p)) for p in result.get("projects", [])})
                return ProjectList(stage + "/+simple", names)
        with http.stream("GET", base + "/", headers={"Accept": JSON_ACCEPT}, follow_redirects=True) as r:
            if r.is_error:
                raise IndexUnavailable(f"{index_url}: HTTP {r.status_code}")
            body = _download_capped(r, MAX_LISTING_BYTES)
            if body is None:
                raise IndexUnavailable(too_many)
            content_type = r.headers.get("content-type", "")
        if "json" in content_type:
            names = [p.get("name", "") for p in json.loads(body).get("projects", [])]
        else:
            names = re.findall(r"<a\s[^>]*>([^<]+)</a>", body.decode("utf-8", "replace"), re.IGNORECASE)
    except (httpx.HTTPError, ValueError) as e:
        raise IndexUnavailable(f"{index_url}: {e}") from e
    unique = sorted({str(canonicalize_name(n.strip())) for n in names if n.strip()})
    if len(unique) > limit:
        raise IndexUnavailable(too_many)
    return ProjectList(base, unique)


def _download_capped(r: httpx.Response, cap: int) -> bytes | None:
    """``r``'s body, or None as soon as it is bigger than ``cap``."""
    if int(r.headers.get("content-length") or 0) > cap:
        return None
    buf = bytearray()
    for chunk in r.iter_bytes():
        buf += chunk
        if len(buf) > cap:
            return None
    return bytes(buf)


def _pick_wheel(files: list[IndexFile]) -> IndexFile | None:
    """A wheel of the newest usable version: no pre-release unless there is
    nothing else; a ``none-any`` wheel when there is one."""
    wheels = [f for f in files if f.is_wheel and f.version is not None and not f.yanked]
    if not wheels:
        return None
    final = [f for f in wheels if not f.version.is_prerelease]  # type: ignore[union-attr]
    pool = final or wheels
    newest = max(f.version for f in pool)  # type: ignore[type-var]
    candidates = [f for f in pool if f.version == newest]
    return next((f for f in candidates if f.filename.endswith("-none-any.whl")), candidates[0])


class _TooBig(Exception):
    pass


def _download(http: httpx.Client, url: str, cap: int) -> bytes:
    with http.stream("GET", url, follow_redirects=True) as r:
        r.raise_for_status()
        data = _download_capped(r, cap)
    if data is None:
        raise _TooBig
    return data


# -- the catalog --------------------------------------------------------------------------


class IndexStatus(BaseModel):
    refreshed_at: float = 0.0
    error: str = ""
    projects: dict[str, str] = Field(default_factory=dict)  # canonical name -> entry key ("": nothing to show)


class _State(BaseModel):
    indexes: dict[str, IndexStatus] = Field(default_factory=dict)


@dataclass
class RefreshReport:
    index_url: str
    projects: int = 0
    read: int = 0  # wheels downloaded and read
    error: str = ""
    problems: dict[str, str] = field(default_factory=dict)  # project -> why it was skipped


class Catalog:
    """The products of some indexes, cached on disk under ``folder``:

    * ``catalog.json``: per index, when it was read and each project's entry key;
    * ``entries/<key>.json``: a :class:`CatalogEntry` (products and not);
    * ``assets/<key>/...``: its images.

    Thread-safe: the hub refreshes in a background thread while pages read.
    """

    def __init__(
        self,
        folder: Path,
        *,
        max_wheel_bytes: int = MAX_WHEEL_BYTES,
        max_projects: int = MAX_PROJECTS,
        workers: int = 8,
    ) -> None:
        self.folder = Path(folder)
        self.max_wheel_bytes = max_wheel_bytes
        self.max_projects = max_projects
        self.workers = workers
        self._lock = threading.RLock()
        self._entries: dict[str, CatalogEntry] = {}
        self._state = self._load_state()
        self.version = 0  # moves on every change (pages poll it)

    # -- disk ---------------------------------------------------------------------------

    @property
    def assets_dir(self) -> Path:
        return self.folder / "assets"

    def _state_path(self) -> Path:
        return self.folder / "catalog.json"

    def _load_state(self) -> _State:
        try:
            return _State.model_validate_json(self._state_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return _State()

    def clear(self) -> None:
        """Forget everything read: the indexes' state, the entries and their images
        (the folder stays, with an empty ``assets``). The next refresh reads every
        index and wheel again."""
        import shutil

        with self._lock:
            for path in (self.folder / "entries", self.assets_dir):
                shutil.rmtree(path, ignore_errors=True)
            self._state_path().unlink(missing_ok=True)
            self.assets_dir.mkdir(parents=True, exist_ok=True)
            self._entries.clear()
            self._state = _State()
            self.version += 1

    def _save_state(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        tmp = self._state_path().with_suffix(".tmp")
        tmp.write_text(self._state.model_dump_json(indent=1), encoding="utf-8")
        tmp.replace(self._state_path())

    def _entry_path(self, key: str) -> Path:
        return self.folder / "entries" / f"{key}.json"

    def entry(self, key: str) -> CatalogEntry | None:
        """The cached entry, or None when there is none, or when an older reader read it (it is
        read again by the next refresh)."""
        if not key:
            return None
        with self._lock:
            if key not in self._entries:
                try:
                    self._entries[key] = CatalogEntry.model_validate_json(
                        self._entry_path(key).read_text(encoding="utf-8")
                    )
                except (OSError, ValueError):
                    return None
            entry = self._entries[key]
            return entry if entry.reader >= READER_VERSION or entry.key.startswith("installed-") else None

    def _store(self, entry: CatalogEntry, assets: dict[str, bytes]) -> None:
        folder = self.assets_dir / entry.key
        for rel, data in assets.items():
            path = folder / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        path = self._entry_path(entry.key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(entry.model_dump_json(indent=1), encoding="utf-8")
        with self._lock:
            self._entries[entry.key] = entry

    def asset(self, path: str | None) -> Path | None:
        """The file of an entry's ``icon`` or screenshot, if cached."""
        if not path:
            return None
        full = (self.assets_dir / path).resolve()
        if self.assets_dir.resolve() not in full.parents or not full.is_file():
            return None
        return full

    # -- reading ------------------------------------------------------------------------

    def status(self, index_url: str) -> IndexStatus | None:
        with self._lock:
            return self._state.indexes.get(index_url)

    def is_stale(self, index_url: str, ttl: float) -> bool:
        """Read too long ago, or some of its entries were read by an older reader (a newer hub
        reads them again now, not in ``ttl``)."""
        s = self.status(index_url)
        if s is None or time.time() - s.refreshed_at > ttl:
            return True
        return any(self.entry(key) is None for key in s.projects.values() if key)

    def entries(self, indexes: Iterable[str], *, products_only: bool = True) -> list[CatalogEntry]:
        """The cached entries of ``indexes``; a project on several indexes
        is taken from the first (the indexes are in priority order)."""
        out: dict[str, CatalogEntry] = {}
        for url in indexes:
            status = self.status(url)
            if status is None:
                continue
            for name, key in status.projects.items():
                if name in out:
                    continue
                e = self.entry(key)
                if e is not None and (e.is_product or not products_only):
                    # the same wheel may be on several indexes: one cached entry
                    out[name] = e if e.index_url == url else e.model_copy(update={"index_url": url})
        return sorted(out.values(), key=lambda e: e.title.lower())

    # -- installed distributions --------------------------------------------------------

    def installed_entry(self, dist: Distribution) -> CatalogEntry:
        """An entry for an installed distribution (its assets are copied in
        the cache, under ``installed-<name>-<version>``)."""
        info = read_distribution(dist)
        name = canonicalize_name(info.name or dist.metadata["Name"])
        key = f"installed-{name}-{re.sub(r'[^A-Za-z0-9.]+', '_', info.version)}"
        entry = build_entry(info, key=key, assets_prefix=key, seen_at=time.time())
        self._store(entry, info.assets)
        return entry

    # -- refreshing ---------------------------------------------------------------------

    def refresh(
        self, index_url: str, http: httpx.Client, on_progress: Callable[[int, int], None] | None = None
    ) -> RefreshReport:
        """Read an index (blocking): list its projects, and read the newest
        wheel of each one this cache has not read yet. On an index error the
        cached projects are kept and the error is recorded."""
        report = RefreshReport(index_url)
        with self._lock:
            previous = self._state.indexes.get(index_url, IndexStatus())
        try:
            listing = list_projects(index_url, http, limit=self.max_projects)
        except IndexUnavailable as e:
            report.error = str(e)
            with self._lock:
                # tried now: not again before the next refresh is due
                self._state.indexes[index_url] = previous.model_copy(
                    update={"error": report.error, "refreshed_at": time.time()}
                )
                self._save_state()
                self.version += 1
            return report
        names = listing.names
        report.projects = len(names)
        done = [0]

        def one(name: str) -> tuple[str, str]:
            try:
                return name, self._read_project(index_url, listing.simple_url, name, http, report)
            except Exception as e:  # noqa: BLE001 - one project never stops the others
                report.problems[name] = str(e) or type(e).__name__
                return name, previous.projects.get(name, "")
            finally:
                done[0] += 1
                if on_progress is not None:
                    on_progress(done[0], len(names))

        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            projects = dict(pool.map(one, names))
        with self._lock:
            self._state.indexes[index_url] = IndexStatus(refreshed_at=time.time(), projects=projects)
            self._save_state()
            self.version += 1
        return report

    def _read_project(
        self, index_url: str, simple_url: str, name: str, http: httpx.Client, report: RefreshReport
    ) -> str:
        wheel = _pick_wheel(index_files(simple_url, name, http))
        if wheel is None:
            return ""
        key = wheel.sha256 or hashlib.sha256(wheel.url.encode()).hexdigest()
        if self.entry(key) is not None:
            return key
        try:
            data = _download(http, wheel.url, self.max_wheel_bytes)
        except _TooBig:
            report.problems[name] = f"{wheel.filename} is bigger than {self.max_wheel_bytes // (1024 * 1024)} MB"
            entry = CatalogEntry(
                name=name,
                distribution=name,
                version=str(wheel.version),
                key=key,
                index_url=index_url,
                title=humanize(name),
                problem=report.problems[name],
                reader=READER_VERSION,  # too big for this reader: not read again until it changes
            )
            self._store(entry, {})
            return key
        if wheel.sha256 and hashlib.sha256(data).hexdigest() != wheel.sha256:
            raise ValueError(f"{wheel.filename}: its sha256 does not match the index")
        info = read_wheel(data)
        report.read += 1
        entry = build_entry(info, key=key, index_url=index_url, assets_prefix=key, seen_at=time.time())
        self._store(entry, info.assets)
        return key

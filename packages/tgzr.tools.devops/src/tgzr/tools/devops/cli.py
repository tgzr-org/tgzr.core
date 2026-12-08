"""``tgzr.tools.devops``: developer tools for the tgzr ecosystem.

Options resolve as flag > env > default. Environment variables use the
``TGZR_DEVOPS_`` prefix and ``__`` between command levels, e.g.
``TGZR_DEVOPS_SKILLS__SYNC__PROJECT_DIR``.

::

    tgzr.tools.devops skills init      # once per machine: the getting-started skill
    tgzr.tools.devops skills sync      # in a project, after `uv sync`
    tgzr.tools.devops skills list
    tgzr.tools.devops skills check [--distribution NAME]
    tgzr.tools.devops hub-data init    # in a project: a tgzr_hub_data.toml to fill (D70)
    tgzr.tools.devops hub-data sync    # services, actions, action contexts into it, from the code (V3-D43, V3-D59)
    tgzr.tools.devops hub-data check   # build the wheel, show what the hub will show

In a tgzr.core checkout (V3-D46: GitHub Actions only builds the release artifacts)::

    tgzr.tools.devops ci all [--slow] [--blender] [--audit] [--keep-going]
    tgzr.tools.devops ci <check>       # workspace, lint, types, skills, schemas, contracts, docs, py310, test, audit, blender
    tgzr.tools.devops image build --version 0.327 [--latest] [--push]   # a released tgzr.orgs.org
    tgzr.tools.devops image build --local                               # the checkout's code
    tgzr.tools.devops image smoke [--image NAME]
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, Field
from pydantic_settings import (
    BaseSettings,
    CliApp,
    CliImplicitFlag,
    CliPositionalArg,
    CliSubCommand,
    CliToggleFlag,
    SettingsConfigDict,
)
from tgzr.tools.devops import ci, image
from tgzr.tools.devops.hub_data import HubDataError, check_project, check_wheel, init_hub_data, sync_hub_data
from tgzr.tools.devops.module_check import ModuleCheckError
from tgzr.tools.devops.skills import SkillError, check_skill, discover, stale, sync, synced

DISTRIBUTION = "tgzr.tools.devops"
INIT_SKILLS = ["tgzr-getting-started"]
PROJECT_TARGETS = [".claude/skills", ".agents/skills"]
USER_TARGETS = ["~/.claude/skills", "~/.agents/skills"]


def _project_dir(path: Path) -> Path:
    path = path.expanduser().resolve()
    if not (path / "pyproject.toml").is_file():
        raise SkillError(f"{path} has no pyproject.toml: run this in your project folder, or give --project-dir")
    return path


class SkillsInit(BaseModel):
    """Install the getting-started skill for your user, before any project exists."""

    target: list[str] = Field(USER_TARGETS, description="skill folders to write (repeatable)")
    force: CliToggleFlag[bool] = Field(False, description="overwrite a synced skill edited by hand")

    def cli_cmd(self) -> None:
        sources = [s for s in discover([DISTRIBUTION]) if s.name in INIT_SKILLS]
        missing = set(INIT_SKILLS) - {s.name for s in sources}
        if missing:
            raise SkillError(f"{DISTRIBUTION} is missing its skills {sorted(missing)}: reinstall it")
        report = sync(sources, [Path(t) for t in self.target], force=self.force)
        print("\n".join(report.lines()))
        print("Next: ask your agent to create a tgzr module, reactor or app; it knows how to start.")


class SkillsSync(BaseModel):
    """Copy the skills of every installed tgzr package into this project's agent folders."""

    project_dir: Path = Field(Path("."), description="the project folder, with its pyproject.toml")
    target: list[str] = Field(PROJECT_TARGETS, description="skill folders, relative to the project (repeatable)")
    force: CliToggleFlag[bool] = Field(False, description="overwrite a synced skill edited by hand")
    check: CliToggleFlag[bool] = Field(False, description="write nothing; fail if a synced copy is stale (ci skills)")

    def cli_cmd(self) -> None:
        project = _project_dir(self.project_dir)
        sources = discover()
        if self.check:
            problems = stale(sources, [project / t for t in self.target])
            if problems:
                print("\n".join(problems))
                raise SkillError("the synced skills are stale: run `tgzr.tools.devops skills sync` and commit them")
            print(f"ok: {len(sources)} skills in sync")
            return
        report = sync(sources, [project / t for t in self.target], force=self.force)
        print("\n".join(report.lines()) or "no skill installed in this environment")


class SkillsList(BaseModel):
    """List the skills installed in this environment, and what each target folder holds."""

    project_dir: Path = Field(Path("."), description="the project folder")
    target: list[str] = Field(PROJECT_TARGETS, description="skill folders, relative to the project (repeatable)")

    def cli_cmd(self) -> None:
        print("Installed in this environment:")
        for s in discover():
            print(f"  {s.name:32} {s.distribution} {s.version}")
        project = self.project_dir.expanduser().resolve()
        for t in self.target:
            print(f"Synced in {project / t}:")
            for name, entry in synced(project / t).items():
                print(f"  {name:32} {entry.get('distribution')} {entry.get('version')}")


class SkillsCheck(BaseModel):
    """Check the installed skills (frontmatter, links, tgzr imports in python blocks)."""

    distribution: list[str] = Field([], description="only the skills of this distribution (repeatable)")

    def cli_cmd(self) -> None:
        sources = discover(self.distribution or None)
        failed = False
        for s in sources:
            problems = check_skill(s.path)
            print(f"{'FAIL' if problems else 'ok  '} {s.name} ({s.distribution} {s.version})")
            for p in problems:
                print(f"     {p}")
            failed = failed or bool(problems)
        if failed:
            raise SystemExit(1)


class Skills(BaseModel):
    """Agent skills shipped by the tgzr packages."""

    init: CliSubCommand[SkillsInit]
    sync: CliSubCommand[SkillsSync]
    list: CliSubCommand[SkillsList]
    check: CliSubCommand[SkillsCheck]

    def cli_cmd(self) -> None:
        CliApp.run_subcommand(self)


class HubDataInit(BaseModel):
    """Write a tgzr_hub_data.toml next to the package's __init__.py, prefilled from pyproject.toml."""

    project_dir: Path = Field(Path("."), description="the project folder, with its pyproject.toml")
    package_dir: Path | None = Field(None, description="the package folder (default: from the entry points)")
    force: CliToggleFlag[bool] = Field(False, description="overwrite an existing file")

    def cli_cmd(self) -> None:
        path = init_hub_data(
            self.project_dir.expanduser().resolve(),
            self.package_dir.expanduser().resolve() if self.package_dir else None,
            force=self.force,
        )
        print(f"wrote {path}: fill it, put the images in {path.parent / 'hub_assets'}, then run hub-data check")


class HubDataCheck(BaseModel):
    """Build the wheel and show what the hub will show for it, with the problems."""

    project_dir: Path = Field(Path("."), description="the project folder, with its pyproject.toml")
    wheel: Path | None = Field(None, description="check this wheel instead of building one")

    def cli_cmd(self) -> None:
        report = (
            check_wheel(self.wheel.expanduser())
            if self.wheel
            else check_project(self.project_dir.expanduser().resolve())
        )
        print("\n".join(report.lines()))
        if report.problems:
            raise SystemExit(1)


class HubDataSync(BaseModel):
    """Write the services, actions and action contexts the code declares into tgzr_hub_data.toml."""

    project_dir: Path = Field(Path("."), description="the project folder, with its pyproject.toml")

    def cli_cmd(self) -> None:
        path, found = sync_hub_data(self.project_dir.expanduser().resolve())
        services = len(found["provides"]) + len(found["requires"])
        print(
            f"wrote {path}: {services} service(s), {len(found['actions'])} action(s), "
            f"{len(found['action_contexts'])} action context(s) (reword their titles there if you like)"
        )


class HubData(BaseModel):
    """What the hub shows for a package (tgzr_hub_data.toml, D70)."""

    init: CliSubCommand[HubDataInit]
    sync: CliSubCommand[HubDataSync]
    check: CliSubCommand[HubDataCheck]

    def cli_cmd(self) -> None:
        CliApp.run_subcommand(self)


class ModuleCheck(BaseModel):
    """Check that your org module's contract imports without the org ([org] extra not installed)."""

    project_dir: Path = Field(Path("."), description="the module project folder, with its pyproject.toml")

    def cli_cmd(self) -> None:
        from tgzr.tools.devops.module_check import check_module_project

        result = check_module_project(self.project_dir)
        if not result.ok:
            print(result.output)
            raise ModuleCheckError(f"{result.contract} does not import without the org")
        print(f"ok: {result.contract} imports without tgzr.orgs.org")


class ModuleCmd(BaseModel):
    """Org module packages (contract-first, V3-D10)."""

    check: CliSubCommand[ModuleCheck]

    def cli_cmd(self) -> None:
        CliApp.run_subcommand(self)


# -- ci (V3-D46) -------------------------------------------------------------------------


def _checks_to_run(names: list[str], *, slow: bool, blender: bool, audit: bool) -> list[str]:
    wanted = list(names) or list(ci.DEFAULT_CHECKS)
    unknown = [n for n in wanted if n not in ci.CHECKS]
    if unknown:
        raise ci.CiError(f"unknown checks {unknown}: among {', '.join(ci.CHECKS)}")
    if blender and "blender" not in wanted:
        wanted.append("blender")
    if audit and "audit" not in wanted:
        wanted.append("audit")
    if slow:  # the slow tests after the fast ones
        wanted.append("test-slow")
    return wanted


class CiOptions(BaseModel):
    repo_dir: Path | None = Field(None, description="the tgzr.core checkout (default: the one around this folder)")
    require_pg: CliImplicitFlag[bool] = Field(
        True, description="the PostgreSQL test variants fail instead of being skipped without a server"
    )
    pg_url: str = Field("", description="a PostgreSQL server for the tests (default: a local pgserver)")
    blender_exe: Path | None = Field(None, description="an installed Blender (default: download it to .tools/blender)")

    def _run(self, names: list[str], keep_going: bool = False) -> None:
        repo = ci.find_repo(self.repo_dir)
        common = {"require_pg": self.require_pg, "pg_url": self.pg_url, "blender": self.blender_exe}
        checks = ci.build_checks(repo, **common)
        slow = ci.build_checks(repo, slow=True, **common)["test"]
        slow.name, slow.description = "test-slow", "pytest -m slow (real uv environments, subprocesses, wheels)"
        selected = [slow if n == "test-slow" else checks[n] for n in names]
        failed = ci.run_checks(repo, selected, keep_going=keep_going)
        if failed:
            raise SystemExit(1)


class CiAll(CiOptions):
    """Run the checks in order (default: every check but audit and blender), with a summary."""

    checks: CliPositionalArg[list[str]] = Field(default_factory=list, description="only these checks")
    slow: CliToggleFlag[bool] = Field(False, description="also the slow tests (about 12 min)")
    blender: CliToggleFlag[bool] = Field(False, description="also the Blender check (downloads Blender once)")
    audit: CliToggleFlag[bool] = Field(False, description="also pip-audit on the locked set")
    keep_going: CliToggleFlag[bool] = Field(False, description="run every check even after a failure")

    def cli_cmd(self) -> None:
        names = _checks_to_run(self.checks, slow=self.slow, blender=self.blender, audit=self.audit)
        self._run(names, keep_going=self.keep_going)


class CiTest(CiOptions):
    """pytest over every package (PostgreSQL variants included); --slow: the slow tests instead."""

    slow: CliToggleFlag[bool] = Field(False, description="the slow tests (-m slow) instead of the fast ones")

    def cli_cmd(self) -> None:
        self._run(["test-slow" if self.slow else "test"])


class CiWorkspace(CiOptions):
    """uv sync --locked, then tools/release.py check."""

    def cli_cmd(self) -> None:
        self._run(["workspace"])


class CiLint(CiOptions):
    """ruff check and ruff format --check."""

    def cli_cmd(self) -> None:
        self._run(["lint"])


class CiTypes(CiOptions):
    """pyright on every package."""

    def cli_cmd(self) -> None:
        self._run(["types"])


class CiSkills(CiOptions):
    """Every skill, and the synced copies at the root."""

    def cli_cmd(self) -> None:
        self._run(["skills"])


class CiSchemas(CiOptions):
    """Event JSON Schemas present and compatible (V3-D8)."""

    def cli_cmd(self) -> None:
        self._run(["schemas"])


class CiContracts(CiOptions):
    """Every module contract imports without its [org] extra (V3-D10)."""

    def cli_cmd(self) -> None:
        self._run(["contracts"])


class CiDocs(CiOptions):
    """Markdown links in docs/ and every README."""

    def cli_cmd(self) -> None:
        self._run(["docs"])


class CiPy310(CiOptions):
    """The packages running inside native apps: their tests on Python 3.10 (V3-D61)."""

    def cli_cmd(self) -> None:
        self._run(["py310"])


class CiAudit(CiOptions):
    """pip-audit on the locked set."""

    def cli_cmd(self) -> None:
        self._run(["audit"])


class CiBlender(CiOptions):
    """Blender: the packages install and import with its Python, then the blender tests."""

    def cli_cmd(self) -> None:
        self._run(["blender"])


class Ci(BaseModel):
    """The repository checks of tgzr.core, run here (V3-D46)."""

    all: CliSubCommand[CiAll]
    workspace: CliSubCommand[CiWorkspace]
    lint: CliSubCommand[CiLint]
    types: CliSubCommand[CiTypes]
    skills: CliSubCommand[CiSkills]
    schemas: CliSubCommand[CiSchemas]
    contracts: CliSubCommand[CiContracts]
    docs: CliSubCommand[CiDocs]
    py310: CliSubCommand[CiPy310]
    test: CliSubCommand[CiTest]
    audit: CliSubCommand[CiAudit]
    blender: CliSubCommand[CiBlender]

    def cli_cmd(self) -> None:
        CliApp.run_subcommand(self)


# -- image --------------------------------------------------------------------------------


class ImageBuildCmd(BaseModel):
    """Build the tgzr.orgs.org image: a released version (from the index) or the checkout's code."""

    version: str = Field("", description="a tgzr.orgs.org version on the index (like the release workflow)")
    local: CliToggleFlag[bool] = Field(False, description="the checkout's code (wheels built here)")
    tag: list[str] = Field(
        default_factory=list,
        description="image names (default: ghcr.io/tgzr-org/tgzr-org:<version>, or tgzr.orgs.org:dev)",
    )
    latest: CliToggleFlag[bool] = Field(False, description="also tag it ghcr.io/tgzr-org/tgzr-org:latest")
    push: CliToggleFlag[bool] = Field(False, description="push the tags (docker login ghcr.io first)")
    index: str = Field(image.DEFAULT_INDEX, description="the package index")
    platform: str = Field("linux/amd64", description="the image's platform")
    repo_dir: Path | None = Field(None, description="the tgzr.core checkout (default: the one around this folder)")

    def cli_cmd(self) -> None:
        repo = ci.find_repo(self.repo_dir)
        version = self.version.removeprefix("v")
        plan = image.plan_build(
            repo,
            version=version,
            local=self.local,
            tags=self.tag,
            latest=self.latest,
            push=self.push,
            index=self.index,
            platform=self.platform,
        )
        tags = image.build_image(repo, plan, index=self.index, version=version)
        print("built " + ", ".join(tags) + (" (pushed)" if self.push else ""))


class ImageSmoke(BaseModel):
    """Check an image: init an org in a fresh volume, install a module, migrate, run, /health."""

    image_name: str = Field(image.LOCAL_IMAGE, alias="image", description="the image to check")
    module_from_index: CliToggleFlag[bool] = Field(
        False, description="install the module by name from the index (a released image), not a wheel built here"
    )
    port: int = Field(18080, description="the host port")
    repo_dir: Path | None = Field(None, description="the tgzr.core checkout (default: the one around this folder)")

    def cli_cmd(self) -> None:
        image.smoke(
            ci.find_repo(self.repo_dir), self.image_name, port=self.port, module_from_index=self.module_from_index
        )


class Image(BaseModel):
    """The tgzr.orgs.org Docker image, built here (docs/deployment.md)."""

    build: CliSubCommand[ImageBuildCmd]
    smoke: CliSubCommand[ImageSmoke]

    def cli_cmd(self) -> None:
        CliApp.run_subcommand(self)


class DevopsCli(BaseSettings):
    """Developer tools for the tgzr ecosystem."""

    model_config = SettingsConfigDict(
        env_prefix="TGZR_DEVOPS_",
        env_nested_delimiter="__",
        extra="ignore",
        cli_prog_name=DISTRIBUTION,
        cli_kebab_case=True,
        cli_hide_none_type=True,
        cli_avoid_json=True,
    )

    skills: CliSubCommand[Skills]
    hub_data: CliSubCommand[HubData]
    module: CliSubCommand[ModuleCmd]
    ci: CliSubCommand[Ci]
    image: CliSubCommand[Image]

    def cli_cmd(self) -> None:
        CliApp.run_subcommand(self)


def main(argv: Sequence[str] | None = None) -> None:
    args = list(argv) if argv is not None else sys.argv[1:]
    try:
        CliApp.run(DevopsCli, cli_args=args)
    except (SkillError, HubDataError, ModuleCheckError, ci.CiError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc


if __name__ == "__main__":
    main()

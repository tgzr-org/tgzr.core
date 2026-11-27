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
    tgzr.tools.devops hub-data sync    # the apps' services into it, from the code (V3-D43)
    tgzr.tools.devops hub-data check   # build the wheel, show what the hub will show
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, CliApp, CliSubCommand, CliToggleFlag, SettingsConfigDict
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
    check: CliToggleFlag[bool] = Field(False, description="write nothing; fail if a synced copy is stale (CI)")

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
    """Write the apps' client services (provided, required) into tgzr_hub_data.toml, from the code."""

    project_dir: Path = Field(Path("."), description="the project folder, with its pyproject.toml")

    def cli_cmd(self) -> None:
        path, found = sync_hub_data(self.project_dir.expanduser().resolve())
        count = sum(len(v) for v in found.values())
        print(f"wrote {path}: {count} service{'s' if count != 1 else ''} (reword their titles there if you like)")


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

    def cli_cmd(self) -> None:
        CliApp.run_subcommand(self)


def main(argv: Sequence[str] | None = None) -> None:
    args = list(argv) if argv is not None else sys.argv[1:]
    try:
        CliApp.run(DevopsCli, cli_args=args)
    except (SkillError, HubDataError, ModuleCheckError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc


if __name__ == "__main__":
    main()

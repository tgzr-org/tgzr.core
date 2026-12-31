# AGENTS.md: working in tgzr.core

This file is for coding agents and maintainers working in this repository. The
binding design is the V3 documentation in `tgzr-org/tgzr.pm.claude` (`V3/`):
read its `README.md`, `decisions.md` and `milestones.md` before a change of
design. **Decisions are binding:** when the code and the docs disagree, follow
the docs, or add a new V3-D entry to `decisions.md` first. Never diverge quietly.

## Commands (always from the repository root)

```sh
uv sync --all-packages                               # every member installed editable in .venv
uv run pytest -m "not slow"                          # fast suite, all packages
uv run pytest -m slow                                # real uv environments, subprocesses, wheel builds
uv run pytest packages/tgzr.libs.package_management  # one package
uv run tgzr.tools.devops ci all                     # every check below, in order, with a summary (V3-D46)
uvx ruff check && uvx ruff format --check            # lint (`ci lint`)
uv run pyright                                       # types (`ci types`)
uv run python tools/release.py check                 # workspace consistency (sources, sibling pins)
uv run python tools/release.py build --version 0.402 --window-programs <dir> --out <dir>   # lockstep release build (0.4xx), nothing uploaded
uv run python tools/check_links.py                   # Markdown links (`ci docs`)
uv run tgzr.tools.devops skills check                # skills: frontmatter, links, imports
uv run tgzr.tools.devops skills sync --project-dir . # re-sync .claude/skills and .agents/skills
```

## Rules

- **Layout:** one folder per distribution under `packages/`, named after it, each with
  `README.md`, `src/` layout, `tests/` and, where it ships skills, `agent_skills/`.
- **Siblings by name only:** a member depends on another member without a version
  (`"tgzr.libs.package_management"`). The root `[tool.uv.sources]` has one
  `{ workspace = true }` line per member; `tools/release.py fix` writes them.
  Releases pin siblings `==X.Y.Z` (V3-D3).
- **Versions:** every package takes its version from the repository tag through
  hatch-vcs (`raw-options = { root = "../.." }`). Never hand-write a version.
- **Tests:** no `tests/__init__.py`. The root `conftest.py` puts every `tests/` folder
  on `sys.path`, so helper modules next to tests need a package prefix
  (`pm_wheels.py`, `hm_wheels.py`); `tools/tests/test_repo.py` enforces it.
  Mark tests `slow` (real uv, subprocesses), `postgres` or `blender` as needed.
- **Python:** 3.12 minimum. Packages that run inside native apps
  (`tgzr.orgs.contract`, `tgzr.orgs.connect`, module contracts, the libraries
  listed under `[tool.ruff.per-file-target-version]`) also support Python 3.10
  (V3-D61).
- **Principles (V1/V2, still binding):** explicit errors that name what to do next;
  typed APIs (pydantic, explicit methods, no `__getattr__` magic); small packages
  discovered through entry points; events are public API (versioned, JSON Schemas);
  configuration resolves flag > environment variable > `.env` > default.
- **Skills are part of the code:** a milestone is not done until the skills that
  describe it are true and synced at the root. `ci skills` fails on stale synced copies.
- **Handoffs:** each milestone ends with a handoff note in `tgzr.pm.claude`: what was
  built, what was checked by hand, what is left.

## Status

See `WORKLOG.md` in `tgzr-org/tgzr.pm.claude` (the project's design and status repository) for the milestone status and the next step.

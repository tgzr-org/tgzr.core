# tgzr.libs.package_management

Package management through [uv](https://docs.astral.sh/uv/), shared by the tgzr org
(module installs, update checks) and the tgzr edge (per-org environments) — spec D48.

- `UVProject`: a uv project (`pyproject.toml`, `uv.lock`, `.venv`) to create, read,
  edit, lock, sync and run. Each uv command streams its output, line by line, to an
  optional `on_event` callback (`UvEvent`: progress, package changes, warnings,
  errors, program output). A sync returns a `SyncReport` read from uv's JSON output
  (a preview feature), or from its text output if that changes. Errors raise
  `ProjectError` with uv's message. Commands run without `--no-config`, so the
  project's own `[tool.uv]` applies.
- `PyProject`: `pyproject.toml` as a pydantic model (`[project]`,
  `[dependency-groups]`, `[tool.uv]` typed; any other key kept). Saving merges it
  into the existing file with tomlkit, so hand-written comments and formatting stay.
- `stream`: run a command and send each output line to a callback.
- `ProjectSnapshot`: keep a uv project's `pyproject.toml`/`uv.lock` and restore them
  (and re-sync) when a change fails.
- `index_versions`, `latest_version`: read a package index through the simple
  repository API (PEP 691 JSON, else PEP 503 HTML). `index_files` gives each file
  with its absolute URL and sha256.
- `Catalog` (D70, the hub): the **products** of package indexes (distributions with
  an app or a branding entry point; libraries are left out), with what a store page
  shows. A wheel is read once (no code runs) and its `CatalogEntry` cached under
  its sha256, with its images. A devpi stage lists its own projects, not its bases'.
  The store data is the publisher's `tgzr_hub_data.toml` (`HubData`, strict: an
  unknown key or topic is an error), placed next to the package's `__init__.py`,
  its image paths relative to it. Missing fields fall back to the package
  metadata: the README's first header (unless it is the package name) or the name
  made readable, the summary, the README (the part between `<!-- hub:start -->`
  and `<!-- hub:end -->` when marked), the author, `project_urls` with known labels.
  Nothing else is fetched: no homepage, favicon or remote image.
- `Target`, `merge`, `resolve`: fold requirements declared by several sources into one
  per package, and resolve them with `uv pip compile` for another machine
  (a Python version and a uv `--python-platform` target). `Target.current()` is
  this machine's target.
- `create_venv`, `pip_install`, `pip_list`, `venv_python`: standalone virtual
  environments filled with `uv pip` (the edge keeps one per org).
- `Plugin`, `PluginManager`: plugins discovered through one entry-point group.
  An entry point may give a plugin instance, a plugin class, a list of these, or a
  callable returning one. Each loaded plugin carries its `PluginOrigin` (group,
  entry point, distribution, version). A plugin that fails to import, resolve or
  pass `PluginManager.validate` (or reuses a name) becomes a `BrokenPlugin` with a
  reason and never stops the others, unless the manager is `strict`.
  `PluginManagerRegistry.report()` lists every manager of the process as plain
  data. `distributions_providing(group)` lists the installed distributions of a group.

uv is a dependency (the `uv` package). `uv_executable()` runs, in this order:
`TGZR_UV` (an explicit path; an error if it is not a file), the uv installed
with this package, then `uv` on `PATH`.

# tgzr.edge.home_manager

The TGZR edge **home dir** (org spec D51). The launcher, the clients and
their plugins read and write the home's internal files only through this
package. No UI.

```
<home>/
  tgzr_home.json                 marks a tgzr home: {"layout": 1, "launcher": [argv], "last_launch": {"org", "client"}}
  .env                           optional; .env files may sit at any level
  orgs/<org-slug>/
    org.json                     {"url", "name"}
    .locks/<name>.lock           HomeManager.file_lock(name)
    client_venvs/<client-slug>/
      client.json                the client spec
      user_packages.json         what the user added (requirements, editable folders)
      current                    the active venv number
      instance.lock  build.lock  launch.lock
      instance.json              the ready signal
      logs/  data/
      1/ 2/ 3_failing/ ...       uv projects, never upgraded in place:
        pyproject.toml  uv.lock  what the venv holds; edit by hand, then `uv sync` there
        .venv/                   the venv
    etc/  apps/  bin/            plugins only
    people/<person>/apps/        plugins only: what is one person's (V3-D94)
```

- **Home dir**: `--home-dir` flag > `TGZR_HOME` > `~/tgzr_home`
  (`home_dir_from(flag)`), never read from a `.env` file.
- **`.env`**: `closest_env_file(focus)` walks up from the folder being worked
  on to the home and returns the first `.env`; only that one is used.
- **Typed API**: `Home`, `OrgHome`, `ClientChain`, `ClientSpec`,
  `InstallStep`, `Venv`, `InstanceInfo`, and the `HomeManager` facade for one
  (home, org, client), built from `TGZR_HOME`, `TGZR_ORG`, `TGZR_CLIENT` with
  `HomeManager.from_env()`.
- **Errors**: `NotAHome`, `LayoutTooNew`, `UnknownOrg`, `AlreadyRunning`,
  `LaunchInProgress`, `BuildError`, `MissingEnv`, `NoLink`, `NoSuchProcess`,
  `NoSuchVenv` (all `HomeError`).

`ClientChain.build(steps)` writes the venv's `pyproject.toml` from the steps
(`build_pyproject`: every step's requirements resolved together, indexes in
step order, editables as path sources, locked for this platform only), then
runs `uv sync`. Venvs are built with the uv that `tgzr.libs.package_management` finds
(`TGZR_UV`, the bundled `uv` package, then `PATH`).

From the root of the `tgzr.core` monorepo, after `uv sync --all-packages`:

```bash
uv run pytest packages/tgzr.edge.home_manager    # -m "not slow" skips the uv build test
```

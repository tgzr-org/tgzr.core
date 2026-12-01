# tgzr.dcc.core

The DCC integration contract of tgzr ([dcc.md](https://github.com/tgzr-org/tgzr.core), V3-D24):
how studio tools run inside a DCC's embedded Python, in the environment of the entity being worked on.

- `DccLauncher` (entry point group `tgzr.launchers`, V3-D60): finds installs (standard
  locations and `TGZR_DCC_<NAME>_PATHS`), probes the DCC's Python and bundled packages
  (cached in `<home>/dcc/<name>/`), and says how to launch it with the bootstrap, as a
  `LaunchRecipe` (data).
- Launchers come from the `launchers` environment profile the org resolves (a studio adds
  `tgzr.dcc.blender` to it). The agent builds it, runs `python -m tgzr.dcc.core.probe` there
  and reads only the catalog it writes: it never imports a launcher.
- The agent (`tgzr.edge.agent`) picks the highest install in the entity's `dcc:<name>`
  version range, asks the org for a lock for the DCC's interpreter and provided packages,
  builds a `--target` package folder with the DCC's Python and launches the DCC with the
  bootstrap.
- `bootstrap.py` (standard library only) runs inside the DCC: package folder first on
  `sys.path`, interpreter checked against the lock header, then the integration
  `tgzr.dcc.<name>` and the plugins of `tgzr.dcc.<name>.plugins`.
- `DccPlugin`, `DccContext` (`session`, `entity`, `agent`, `lock_hash`), and one context
  per process: a work file from another lock hash offers a relaunch.
- `tgzr.dcc.core[org]` adds the module contribution putting `tgzr.dcc.<name>` in every
  `dcc:<name>` environment.

The skill `tgzr-dcc-plugin` (shipped here) explains how to write a DCC plugin.

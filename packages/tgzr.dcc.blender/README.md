# tgzr.dcc.blender

tgzr inside **Blender 5.3** (Python 3.13), on the `tgzr.dcc.core` contract.

- `BlenderLauncher` (entry point group `tgzr.launchers`, V3-D60): standard install folders
  per OS (Steam and Windows Store included), `TGZR_DCC_BLENDER_PATHS`; probe with
  `blender -b --factory-startup --python-expr`; launch with `blender [file] --python <bootstrap>`.
  To support Blender, an org adds `tgzr.dcc.blender` to the `launchers` environment profile
  (usually at the org root).
- The built-in TGZR add-on: top-bar **TGZR** menu (context, Open in TGZR, Switch
  context..., plugins loaded and refused), `tgzr_context` scene property written on save,
  relaunch offered when a file from another environment is opened.
- `BlenderPlugin` (entry point group `tgzr.dcc.blender.plugins`) with `ctx.menu(label,
  operator)` and `ctx.register_class(cls)`.
- The example plugin (`tgzr.dcc.blender.example`), disabled unless the org's spec adds
  `tgzr.dcc.blender[example]` and `TGZR_DCC_PLUGINS=example`: context tasks, Mark done,
  Submit render.

Tests: `uv run pytest packages/tgzr.dcc.blender`; the tests marked `blender` run when
`TGZR_TEST_BLENDER` points at a Blender 5.3 executable.

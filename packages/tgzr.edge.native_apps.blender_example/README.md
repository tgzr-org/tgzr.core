# tgzr.edge.native_apps.blender_example

An example of **tools inside Blender** for Native Apps (V3-D61): a package installed in
Blender's environment, loaded by a **startup hook** that the Blender plugin
([tgzr.edge.native_apps.blender](../tgzr.edge.native_apps.blender)) calls once Blender has
started. Copy it to start your own.

It adds:

- a **Hello TGZR** menu in the top bar, with a **Hello** command;
- a **Hello TGZR** tab in the 3D viewport's side panel (**N**), with a **Hello** button.

Both run the operator `tgzr_hello.hello`: a text object reading "world" at the 3D cursor.

```toml
[project]
requires-python = ">=3.10"   # Blender's own Python runs it
dependencies = []            # bpy comes with Blender

[project.entry-points."tgzr.native_apps.blender.startup"]
hello_tgzr = "tgzr.edge.native_apps.blender_example:register"   # called without arguments
```

`register` imports `bpy` inside the function: the package must import outside Blender too.

## Getting it into Blender

- **For an entity:** add it to the entity's settings (`native_apps.settings`, `apps.blender`):
  `{"op": "add", "requirement": "tgzr.edge.native_apps.blender_example"}`. Every Blender started
  by Native Apps in that entity, or below it, gets it (once released on the org's indexes).
- **While developing:** in Native Apps > Blender, open **Advanced** and add this folder under **Editable packages**.
  Every Blender you start on your computer gets your working copy; edit the code and restart
  Blender. Its build backend (hatchling, hatch-vcs) comes from the org's indexes.

## Tests

`TGZR_TEST_BLENDER=<blender> uv run pytest -m blender packages/tgzr.edge.native_apps.blender_example`
builds the wheel, starts a background Blender through Native Apps, and runs the command.

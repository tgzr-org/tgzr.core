# tgzr.edge.native_apps.blender_ui (deprecated)

**Renamed `tgzr.edge.native_apps.blender_appui`.** This package only depends on the new one and
re-exports it; loading it prints a deprecation warning. In your package, replace the
requirement `tgzr.edge.native_apps.blender_ui` with `tgzr.edge.native_apps.blender_appui` and
the imports `tgzr.edge.native_apps.blender_ui` with `tgzr.edge.native_apps.blender_appui`.

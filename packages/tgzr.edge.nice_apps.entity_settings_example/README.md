# tgzr.edge.nice_apps.entity_settings_example

An example app for [tgzr.edge.nice_client](../tgzr.edge.nice_client): **settings inherited down
the entity tree** (V3-D49), with its org module
[tgzr.orgs.modules.entity_settings_example](../tgzr.orgs.modules.entity_settings_example).

Settings keys are declared by org modules, so an app that needs settings needs its module on the
org. This app checks with `app.modules_available(["entity_settings_example"])` and says what is
missing when the org lacks it.

Its page (`/apps/entity_settings_example`) shows the color and the tags of the entity picked in
the header (the organization without one), and where each comes from: "set here", "from PX",
"from the organization" or "default".

- **Set here** sets one field at this level; **Reset to inherited** gives it back to the level above.
- Each field is inherited on its own: set a shot's color and keep its project's tags.
- Adding or removing a tag sets the whole list here: a list replaces the inherited one (not merged).
- The page follows changes made elsewhere (`@app.on_org_events("settings.Value")`) and the
  picked entity (`@app.on_context_change`).

Reading typed values elsewhere in an app:

```python
from tgzr.orgs.modules.entity_settings_example import contract

look = await run.io_bound(app.context.settings, contract.look)  # EntityLook, cached per entity
```

Who may change them is the module's business (see its README): every member on the organization,
and whoever sees an entity.

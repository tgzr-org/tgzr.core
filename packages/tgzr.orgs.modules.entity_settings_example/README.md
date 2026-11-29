# tgzr.orgs.modules.entity_settings_example

An example [tgzr.orgs.org](../tgzr.orgs.org) module: **settings inherited down the entity tree**
(V3-D49). Its desktop app is
[tgzr.edge.nice_apps.entity_settings_example](../tgzr.edge.nice_apps.entity_settings_example).

The module has no data of its own: it declares one settings key, `entity_settings_example.look`,
and the org's `settings` builtin stores, folds and checks the values.

```python
class EntityLook(BaseModel):
    color: str = "#808080"  # #rrggbb
    tags: list[str] = []
```

- Set on the organization or any entity, a value applies to the entities below until one of them
  sets its own. Each field is inherited on its own: a shot can set its color and keep its
  project's tags.
- A tag list set on a level **replaces** the inherited one (lists are not merged).
- "Reset to inherited" (`settings.Value.unset`) gives a field back to the level above.
- Who may change the values is the key's own permission, `entity_settings_example:edit`: every
  member on the organization's level, and whoever sees an entity (its viewers, through access
  grants: a project granted to every member, subject `org:self#member`, opens it to all). An org admin can also
  give it to a role on the Roles page: role permissions apply to every entity. Reading is
  `settings:read`, as for any key.

```python
from tgzr.orgs.modules.entity_settings_example import contract

look = session.settings(contract.look, entity_id)  # EntityLook(color=..., tags=[...])
```

Install it on an org with `tgzr.orgs.org modules install tgzr.orgs.modules.entity_settings_example`
(or the checkout's path on a dev org that allows local modules), then restart the org.

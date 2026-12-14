# tgzr.edge.nice_apps.settings_editor

**Settings**, an app of [tgzr.edge.nice_client](../tgzr.edge.nice_client) (V3-D74): the
settings that org modules declare (V3-D49), inherited down the entity tree. It shows what each
entity gets and where each value comes from, and edits them where the member may.

- **A tab per key** (`settings.keys`), sorted by title; a filter above them when there are more
  than eight.
- **The entity tree**, on the left: the organization first, children loaded on expand. For the
  open key only, a badge counts the fields an entity sets, and a dot on a collapsed entity says
  that levels below set some (`settings.overrides`). Entities that cannot hold a `top_level` key
  are dimmed.
- **The selected level**, on the right, as an entity path (with its entities' actions), the
  key's title and three views (the choice is kept per user, user document `prefs`):
  - **Form:** each field with its value and its origin (set here, from a level, or the
    default). Clicking the origin unfolds every level that sets the field, the winning value
    highlighted and the overridden ones struck. **Set here**, **Edit** and **Reset to
    inherited** are staged; **Save…** shows the changes, the levels below that keep their own
    value, and takes an optional message (kept forever: no personal data).
  - **Cascade:** fields against levels (default, organization, each ancestor, the entity), who
    changed each level and when.
  - **Compare:** the level's children against the fields, the values set on a child in bold.
    Click a row to open it; **Reset selected** gives the selected rows back to inherited.
- **Who may edit** is asked (`access.check` with the key's write permission); without it the
  page is read-only and says why.
- **Forms come from the keys' JSON Schemas**, with no package per key: simple fields with
  `PydanticForm`, cascading types (`x-tgzr-cascading`) with lists of operations and maps of
  entries, and the hints `x-tgzr-choices` and `x-tgzr-schema-from` (used by `naming.scheme`).
- **The URL** holds the state: `/apps/settings_editor/?entity=<id>&key=<name>&view=form|cascade|compare`.

## Actions (V3-D58)

- **Edit settings** in `entity_browser.*`, `manage.entity_path` and `manage.context`: opens the
  page on that entity.
- **Contexts offered:** `settings_editor.key_toolbar` (above a key's tab) and
  `settings_editor.compare_toolbar` (above the Compare table, the selected children as
  `EntityRef`); item `SettingsKeyAt` (`tgzr.orgs.contract.builtins.settings`). An action for one
  key filters with `when=lambda ctx: ctx.item.key == "<name>"`.

Client API 3.5. Design: `tgzr.pm.claude/V3/settings.md` ("The Settings app").

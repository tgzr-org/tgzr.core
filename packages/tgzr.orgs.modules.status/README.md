# tgzr.orgs.modules.status

The org side of entity statuses (V3-D75): which statuses an entity may have.

- **Schemes** come from modules: a scheme is a named, ordered list of statuses (code,
  label, colour, meaning). This module contributes `basic` (`todo`, `in_progress`, `done`, `cancel`) and
  `production` (`waiting`, `ready`, `in_progress`, `review`, `retake`, `approved`, `on_hold`,
  `omitted`) to its `status.schemes` extension point. A module adding a scheme requires
  `status` and contributes a `SchemeProvider`.
- **One scheme per entity type, at any level:** the settings key `status.scheme` maps
  entity types to scheme names (`by_type`, each entry cascading on its own), so a project can
  give its shots another scheme than the org's. A scheme that is not installed is refused. Where
  nothing is chosen, a module's own entity types have the scheme it brings for them
  (`SchemeProvider(default_for=("wish",))`).
- **The rule**, checked by the org when an entity is created and on `change_status`: a type
  without a scheme takes any status; with one, `""` (none yet) or one of its statuses. Moving
  an entity or changing the setting leaves existing statuses as they are.
- **Queries:** `status.schemes` (the installed ones) and `status.choices` (what each of up
  to 1,000 entities may have), for every member.

The status itself stays on the entity (`entities.Entity.change_status`): it never cascades.

Contract-first (V3-D10): clients import `tgzr.orgs.modules.status.contract`; the org installs
`tgzr.orgs.modules.status[org]` (module API 3.1). Design: `tgzr.pm.claude/V3/status.md`.

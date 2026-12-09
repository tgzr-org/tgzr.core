# tgzr.orgs.modules.naming

The org side of naming (V3-D64): where each entity's folders, files and scene items go.

- **Schemes** come from modules: this module contributes `default` (each entity's folder is
  its code; files are `<code>[-<name>][-v###].<ext>`) to its `naming.schemes` extension point.
  A module adding a scheme requires `naming`, contributes a `SchemeProvider` and installs the
  scheme's client package with `edge_requirements` (example: `tgzr.orgs.modules.naming_typed`).
- **One scheme per top-level entity** (an entity directly under the org root, whatever its
  type): the settings key `naming.scheme` is set on the org root (every top-level entity's
  default) or on a top-level entity, never lower. A scheme that is not installed, or options
  set without their scheme, are refused.
- **`naming.schemes`** lists the installed schemes and their options' JSON Schema.
- Every member's client gets `tgzr.libs.naming`, which computes the names.

Contract-first (V3-D10): clients import `tgzr.orgs.modules.naming.contract`; the org installs
`tgzr.orgs.modules.naming[org]`. Design: `tgzr.pm.claude/V3/naming.md`.

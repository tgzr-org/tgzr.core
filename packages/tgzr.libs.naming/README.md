# tgzr.libs.naming

Naming on clients (V3-D64): where each entity's folders, files and scene items go, and which
entity a path names. No UI; Python 3.10 and up (DCCs, native apps).

```python
from tgzr.libs.naming import FileSpec, Naming

naming = Naming(session)  # an OrgSession
naming.folder(shot_id)  # "PX/EP01/SH010"
naming.file(shot_id, FileSpec(name="comp", version=12, ext="exr"))  # "PX/EP01/SH010/SH010-comp-v012.exr"
naming.entity_of("PX/EP01/SH010/SH010-comp-v012.exr")  # Located(entity, rest, spec)
```

- **Paths** are POSIX, relative to a storage's root. The first folder is the code of the top-level entity
  (an entity directly under the org root, whatever its type); its scheme (settings key
  `naming.scheme`) names the rest.
- **Schemes** (entry point group `tgzr.naming.schemes`) are pure functions of an entity's
  chain: `segments` (one or more folders per entity), `file_name` / `parse_file_name`,
  `scene_segments` / `parse_scene`. `default` is here: codes, files
  `<code>[-<name>][-v###].<ext>`.
- **Refused, never rewritten:** `Unnameable` (a character Windows, macOS or Linux refuses, a
  reserved name, too long), `Ambiguous` (two siblings with the same folder, without case),
  `NoEntity`, `UnknownScheme`.
- **`NamingService`** for NiceApps, scripts and DCC plugins (service package; blocking calls).
- **`tgzr.libs.naming.testing`**: `FakeTree` and `assert_round_trips` for any scheme.

The org side is `tgzr.orgs.modules.naming`. Design: `tgzr.pm.claude/V3/naming.md`.

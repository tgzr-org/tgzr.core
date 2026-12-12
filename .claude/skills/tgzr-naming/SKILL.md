---
name: tgzr-naming
description: Use tgzr naming (V3-D64), which says where each entity's folders, files and DCC scene items go and which entity a path names, or write a naming scheme. Use when an app, a script, a DCC plugin or a reactor needs an entity's folder or a file name (NamingService, tgzr.libs.naming.Naming, FileSpec), finds the entity of a path (entity_of, Located), names files in an entity's sub-folders (FileSpec.folder, NamingScheme.sub_folders, such as work/ and pub/ folders), places entities in a Blender scene as collections (tgzr.dcc.blender.naming), chooses a top-level entity's scheme (the naming.scheme settings key), writes a scheme (a NamingScheme subclass with the tgzr.naming.schemes entry point, a SchemeProvider contributed to naming.schemes), or tests one (tgzr.libs.naming.testing).
---

# Naming for tgzr

Naming answers two questions the same way everywhere: **where does this entity's work go**
(folders, file names, scene items) and **which entity is this path**. Each top-level entity (an
entity directly under the org root, whatever its type) chooses a **scheme**, which org modules
bring.

| Package | Role |
|---|---|
| `tgzr.orgs.modules.naming` | the org module: the `naming.scheme` settings key (org root and top-level entities only), the `naming.schemes` extension point and query, the `default` scheme's provider |
| `tgzr.libs.naming` | clients, no UI, Python 3.10+: `NamingScheme`, `DefaultScheme`, `Naming`, `NamingService`, `testing`; ships this skill |
| `tgzr.orgs.modules.naming_typed` + `tgzr.edge.naming.typed` | the example scheme `typed`: `<type>_<code>` folders |
| `tgzr.dcc.blender.naming` | entities as nested collections in a Blender scene |

## Paths

POSIX, relative to a storage's root (combine with `tgzr.libs.storage.paths.local_path`):

```
<top-level code>/<segments of each entity below the top-level entity>/[<sub-folder>/...]<file name>
PX/EP01/SH010/SH010-comp_main-v012.exr          (default)
PX/episode_EP01/shot_SH010/SH010-comp-v012.exr  (typed)
PX/EP01/SH010/anim/pub/anim/v003/<file name>    (a scheme giving tasks work/ and pub/)
```

- The **top-level entity's folder is always its code**: a path finds its top-level entity,
  and so its scheme.
- The **scheme names the rest**: one or more nested folders per entity (`shots/SH010` is
  allowed), and file names.
- A **file always belongs to an entity** and lives in its folder, or below one of the
  entity's **sub-folders** when its scheme declares some (V3-D69): `sub_folders(chain)`, per
  entity (for example `work` and `pub` for tasks only). `default` and `typed` declare none.
  Below a sub-folder, every name is a file or folder of that entity (no entity lives there).
- **Refused, never rewritten:**
  - `Unnameable`: a character Windows, macOS or Linux refuses (`<>:"/\|?*`, control
    characters), a name ending with a dot or a space, `CON`/`NUL`/`COM1`..., `.tgzr`, more than
    100 characters;
  - `Ambiguous`: two siblings whose folders are the same **without case**, or where one's
    folders start with all of the other's, or a child whose folder is one of its parent's
    sub-folders;
  - `NoEntity`: no top-level entity matches, or the caller may not read the entity's ancestors;
  - `UnknownScheme`: the scheme's client package is not on this computer.

  All are `NamingError`; the message names the entity and what to do.

## Using it

```python
from tgzr.libs.naming import FileSpec, NamingService, SceneSpec

naming = ctx.service(NamingService)  # a DCC plugin; a script: script.current.service(...)
naming.folder(shot_id)  # "PX/EP01/SH010"
naming.file(shot_id, FileSpec(name="comp_main", version=12, ext="exr"))
located = naming.entity_of("PX/EP01/SH010/renders/beauty.0001.exr", allow_partial_match=True)
located.entity, located.rest, located.spec  # the shot, "renders/beauty.0001.exr", None
naming.check(top_level_id)  # a top-level entity's id: [Problem(entity, reason)], what cannot be named
```

- **Blocking calls** (org queries): in a NiceApp, `await run.io_bound(naming.get().folder, id)`.
- **Nothing is cached between calls**, so a rename, a move or a scheme change shows at once.
- `entity_of` returns the entity the path names and the **rest** (a file of the entity). `spec`
  is set when the rest is one file name the scheme gave. A path that goes on below the deepest
  entity it reaches (folders that are not entities) raises `NoEntity`, with `e.located` set;
  pass `allow_partial_match=True` to get that deepest entity instead (`located.partial`).
- **Sub-folders:** `FileSpec(folder=("pub", "anim", "v003"), name=..., version=3, ext=...)`
  puts the file below the entity's folder. `folder[0]` must be one of the entity's
  sub-folders, spelled as the scheme gives it (otherwise `Unnameable`, naming the ones it has);
  each segment is checked. On the way back, any name below a sub-folder belongs to the entity,
  never a partial match: `located.folder` (`("pub", "anim_cache", "v003")`), `located.name`
  (`"lola.abc"`, the last segment), `located.sub_folder` (`"pub"`), and `located.spec` with its
  `folder` set when the scheme gave the name (`None` otherwise). An unknown folder anywhere
  else is still a partial match, so a mistyped code is caught.
- `FileSpec(ext, name="", version=None, folder=())`: under `default` the name is
  `<code>[-<name>][-v###].<ext>`. A `name` with `-`, or one that reads as a version (`v2`), is
  `Unnameable`. `_` is fine.
- Without a session (`Naming(session)` directly): any object with `query(ref, params)` and
  `settings_explain(ref, entity_id)`, such as `tgzr.orgs.connect.OrgSession`.

## Blender scenes

```python
from tgzr.dcc.blender.naming import collection_for, entity_of

coll = collection_for(naming, bob_id, SceneSpec(instance="2"))  # chars > bob-2, created if missing
entity, spec = entity_of(naming, top_level_id, coll)  # back, under the open file's top-level entity
```

- One collection per scene segment, under the scene's collection. `default` uses the codes
  below the top-level entity, with `-<instance>` on the last one.
- Blender names are unique in a file and case-sensitive, at most 255 bytes (Blender 5). A
  segment over 255 bytes is `Unnameable`. A name used elsewhere in the file raises `NameTaken`
  instead of becoming `.001`.

## Choosing a top-level entity's scheme

The settings key `naming.scheme` (`NamingSettings(scheme="default", options={})`):

- **Set on the org root** (every top-level entity's default) **or on a top-level entity**,
  never lower: `levels="top_level"` refuses it below. That value means the org root and its
  direct children, whatever their type.
- **The options go with the scheme set at the same level.** A level setting `options` sets
  `scheme` too, and a top-level entity choosing a scheme without options gets that scheme's
  defaults, never the org root's options.
- **The org refuses:** a scheme that is not installed (naming the module to install), invalid
  options, and options without their scheme.
- Read by every viewer of the top-level entity (`naming:read`: entity viewer, org member);
  written with `settings:write` (entity manager, org admin). The admin UI's Entities page
  shows it on the org root and top-level entities only.

## Writing a scheme

Two packages, like storage types:

```python
# the org module (tgzr.orgs.modules.naming_mine/server.py)
from tgzr.orgs.modules.naming.server import SchemeProvider

module = Module(
    namespace="naming_mine",
    version=__version__,
    publisher="acme",
    org_api=">=2.2,<3",
    requires=("naming",),
    contributes={"naming.schemes": [SchemeProvider("mine", "Mine", MineOptions)]},
    edge_requirements=lambda edge: (
        [f"acme.naming.mine=={edge.client_version}"] if edge.client_name == "tgzr.edge.nice_client" else []
    ),
)


# the client package (entry point group tgzr.naming.schemes: mine = "acme.naming.mine:MineScheme")
class MineScheme(DefaultScheme):  # or NamingScheme, with all five methods
    name = "mine"
    options_model = MineOptions  # every field has a default

    def segments(self, entity, parents):
        return (f"{entity.type}s", entity.code)  # nested folders: shots/SH010
```

- A scheme is a **pure function** of the chain from the top-level entity to the entity (`EntityRow`:
  `type`, `code`, `name`, `attributes`): no network, no settings beyond `self.options`.
- **Sub-folders** (optional): override `sub_folders(chain) -> tuple[str, ...]` (default `()`),
  for example `("work", "pub") if chain[-1].type in ("shot_task", "asset_task") else ()`.
  `file_name` gets the spec with its `folder`, so files may be named differently there;
  `parse_file_name` gets the name only (`Naming` sets `folder` from the path).
- `segments(entity, parents)` is never called for the top-level entity.
- **Path → entity is not parsed.** `Naming` walks the tree and matches each child's
  `segments()`, so the way back always agrees with the way out. Only `parse_file_name` and
  `parse_scene` parse; return `None` for a name the scheme did not give.
- **Make segments unique among siblings** (without case), or `check` reports `Ambiguous`.
  `typed` exists for siblings of different types sharing a code.
- Check your own segments with `check_segment(text, "what it is")`; never rewrite a name.

## Testing

```python
from tgzr.libs.naming.testing import FakeTree, assert_round_trips

tree = FakeTree()
px = tree.add("project", "PX")
sh010 = tree.add("shot", "SH010", tree.add("episode", "EP01", px))
tree.set_scheme(px.id, "mine", {"sep": "_"})
naming = tree.naming({"default": DefaultScheme, "mine": MineScheme})
assert naming.folder(sh010.id) == "PX/episodes/EP01/shots/SH010"
assert_round_trips(naming, [sh010], [FileSpec(name="comp", version=3, ext="exr")])
assert naming.check(px.id) == []
```

`assert_round_trips` also checks that a name the scheme did not give, below each of an
entity's sub-folders, finds the entity (give specs with a `folder` only for entities that have
it). `FakeTree` answers `entities.path`, `entities.children` and `settings.effective` for
`naming.scheme`. `hidden` holds ids the caller may not read. Against a real org, see
`tgzr.orgs.modules.naming`'s tests (`Naming(OrgSession(...))`).

Design: `tgzr.pm.claude/V3/naming.md` (V3-D64, sub-folders V3-D69).

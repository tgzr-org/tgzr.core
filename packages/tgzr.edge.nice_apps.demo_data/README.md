# tgzr.edge.nice_apps.demo_data

Demo data for [tgzr.edge.nice_client](../tgzr.edge.nice_client): projects, episodes, shots,
assets and their tasks to test with (entity collections, views, the entity browser). No org
module: it uses the `entities` builtin only.

**Create Entities** (`/apps/demo_data`):

- **Create Project**: a project code, a project name, an episode count and a shot count per
  episode. The project goes under the organization; its episodes are `EP01`, `EP02`..., each
  with shots `SH010`, `SH020`...
- **Create Episodes**: under the current entity (picked in the header), each with its shots.
- **Create Shots**: under the current entity.
- **Create Assets**: in the current entity's project, whatever is missing of: the `assets`
  entity (code `assets`), the asset types `chars`, `sets`, `props`, `bg`, and the assets
  `chars/alice`, `chars/bob`, `sets/kitchen`, `props/table`, `props/glass`, `props/chair`,
  `bg/sunset`. The dialog says what it will create, or that everything exists.

Every created shot gets the `task` entities `anim`, `render`, `comp`; every created asset the
`task` entities `modeling`, `rig`, `surf`. There is one `task` type, as everywhere in tgzr: an app
tells a shot task from an asset task by its ancestors' types.

Episodes and shots continue after the highest existing code under the current entity (`EP03`
then `EP04`; `SH030` then `SH040`). Their dialogs ask for a confirmation naming the entity's
path. Each entity is one `entities.Entity.create` command, parents first; a refusal stops the
run and says how many were created.

The page says which entity types are missing (or do not accept their parent) and links to
**Entity Types** (`/apps/demo_data/types`). There, **Set up episodic project entity types**
defines the missing ones and adds the missing parents to the defined ones, keeping their other
parents (org admin commands):

| type | under |
|---|---|
| `project` | the organization |
| `episode` | `project` |
| `shot` | `episode` |
| `assets` | `project` |
| `asset_type` | `assets` |
| `asset` | `asset_type` |
| `task` | `shot`, `asset` |

An org made from the `minimal` template has `task` under `project`: the page adds `shot` and
`asset`, and `task` stays allowed under `project`.

The plans (codes, names, the tree) are pure: `tgzr.edge.nice_apps.demo_data.plan`.

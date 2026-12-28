---
name: tgzr-entities-access
description: Work with the tgzr org's entity tree (projects, episodes, shots, tasks as typed entities) and its relation-based access control (tuples like entity:<id>#viewer@user:<iss>|<sub>, groups, permission bindings, the closure index). Use when a module extends an entity type, declares which relations grant its permissions, checks permissions on an entity with on=, filters query rows to what the caller may see, grants or revokes access, or explains why someone was refused (permission_denied).
---

# Entities and access in a tgzr org

Two built-in modules of `tgzr.orgs.org` (namespaces reserved):

- **`entities`**: the org's tree of typed entities (V3-D15).
- **`access`**: relation tuples and permission bindings (V3-D16), read through
  a closure index (V3-D17).

## The entity tree

- **Types** are data: `entities.EntityType.define {name, title, icon,
  allowed_parents, attributes_schema, code_pattern}`. `icon` is a Material icon
  name (clients show `label` when empty). `allowed_parents` lists type names, or
  `"org"` for the top level. `update` takes the same fields but the name and
  replaces the whole definition: send back what you do not change. The
  `minimal` template (setting `entity_template`) seeds `folder` (top level,
  `folder_open`), `project` (under a folder or at the top level, `folder`) and
  `task` (under a project, `task_alt`); admins add `episode`,
  `shot`, `asset`… for their studio, from the admin UI's Entities page too
  (define, or edit a type's title, icon and parents).
- **Entities**: `entities.Entity.create {type, code, parent_id, name,
  attributes}`, then `rename`, `move`, `change_attributes`, `change_status`,
  `archive`, `restore`. The org refuses a parent the type does not allow, a
  code that does not match the type's pattern, attributes that do not match its
  JSON Schema, and a move under the entity's own subtree.
- **Projects are not root entities.** Only admins write at the top level
  (`entities:write` on `org:self` binds to no relation but `admin`). An admin
  creates a root folder such as "Projects" and grants who may create projects
  under it (`entity:<projects>#editor@group:producers#member`, or
  `@org:self#member` for every member); members then create projects there.
  Examples, tests and docs show that shape, never a member creating a
  top-level project.
- **Reading**: queries `entities.children`, `entities.get`, `entities.search`,
  `entities.path` (root first) and `entities.types`. Rows are only the
  entities the caller may read. `entities.search {text, type, under, limit,
  offset}` matches code or name, optionally one type and only the descendants
  of `under`, shallowest first; `offset` pages through the results. A `text`
  with `/` is a path (V3-D72): `"projB/bob"` (or `"projB / bob"`) is an entity
  matching `bob` with an ancestor matching `projB` (pieces in any order, without
  case). Codes and names never contain `/` (`create` and `rename` refuse it).
- **Projections** you may join in your own queries: `entities_tree` (one row
  per entity, with a materialized `path`) and `entities_ancestors` (closure
  table: `ancestor_id`, `descendant_id`, `depth`, depth 0 is the entity itself).

```python
from tgzr.orgs.contract.builtins.entities import EntityRow, create_entity
from tgzr.orgs.org.builtin.entities import tree as entities_tree
```

### Extending an entity type

A module adds its own state to entities of one type with an **extension
aggregate**: its stream id is the entity's id, and its commands declare
`extends=` the entity type. The first command on an entity creates the
extension (`OrgAggregate.blank(id)`) after the bus checked that the entity
exists and has that type. `on=entity_on` checks the permission on the entity.

```python
from tgzr.orgs.org.builtin.entities import entity_on
from tgzr.orgs.org.modules import CommandCtx, Module, OrgAggregate, event

module = Module(
    namespace="tasks",
    version="1.0.0",
    publisher="platform",
    permissions={
        "tasks:read": {"entity": "viewer", "org": "member"},
        "tasks:write": {"entity": "contributor", "org": "admin"},
    },
)


class Assignment(OrgAggregate):
    TOPIC = "tasks.Assignment"
    assignee: str | None = None

    def access_object(self) -> str:
        return f"entity:{self.id}"  # its events are readable by who may read the entity

    ...


@module.command(contract.assign_task, aggregate=Assignment, permission="tasks:write", on=entity_on, extends="task")
def assign(ctx: CommandCtx, agg: Assignment, payload): ...
```

`tgzr.orgs.modules.tasks` is the worked example (contract, server, board query
joining `entities_tree`).

## Relations

A **tuple** says a subject holds a relation on an object:
`entity:8c0e#viewer@user:https://idp.example|alice`.

- **Objects**: `entity:<id>`, `org:self`, `group:<name>`.
- **Subjects**: `user:<issuer>|<subject>`, `service:<client id>`, a userset
  `group:<name>#member` (or `entity:<id>#editor`), and `*` (every member, only
  on `org:self#member`). Cross-org (links, below): `org:link:<id>`, a linked
  org acting as an org. There are no cross-org usersets (V3-D38): the model
  refuses `org:link:<id>#<group>`.
- **The built-in model**:
  - `entity`: `owner` ⊂ `manager` ⊂ `editor` ⊂ `contributor` ⊂ `viewer`
    (each includes the one before), and every relation but `owner` is
    inherited from the parent: a viewer of a project views every shot and task
    under it.
  - `org`: `admin` (grants every permission on every object), `member`
    (includes `admin`), `reactor`.
  - `group`: `member` (groups nest: `group:leads#member@group:sups#member`).
- **No deny tuples**: narrow access by granting lower in the tree, not at the
  parent.

Grant and revoke with the `access` module (permission `access:admin`, checked
on the tuple's object: a project manager grants on their subtree only):

```python
from tgzr.orgs.contract.builtins.access import Grant, grant, revoke
```

`POST /commands {"command": "access.Tuple.grant", "payload": {"object":
"entity:8c0e", "relation": "viewer", "subject": "group:layout#member"}}`.
Granting twice or revoking a missing tuple is a no-op.

## Linked orgs (cross-org)

Orgs connect only through **links** (built-in module `links`, reserved
namespace). A link lets an org act **as an org** in another org; people are
never linked (V3-D38). Both orgs must use the same OIDC issuer; linking orgs
with different issuers is refused.

- **Handshake:** an admin of the requesting org sends `POST /links {target_url,
  connections}`; the target's admin answers `POST /links/{id}/accept
  {relations, connections}` (or `/refuse`), or the target's `links.Policy.set
  {auto_accept: [urls or "*"], default_grants}` accepts at once (a service
  org uses `"*"`: no manual action). Two orgs have at most one established
  link.
- **An org is its public address** (V3-D90): set `PUBLIC_URL`, there is nothing
  to create at the identity provider. It signs its calls with its own key, which
  the other org reads at that address (`https`, except between orgs on one
  computer).
- **An org that cannot be reached** asks with `by_code: true`: `POST /links`
  answers with a `code`, which its admin tells the target's admin, who sends it
  as `code` with `/accept`. No policy accepts such a request. That org is never
  called: it asks the target by itself.
- **What the target grants**, written as tuples by `links.Link.Accepted`:
  `relations` to the link principal (`entity:<id>#contributor@org:link:<id>`),
  and service connections for the requester's apps.
- **The link principal:** the requesting org's token resolves to a principal
  of kind `link` whose only subject is `org:link:<id>`; the events it writes
  have `tgzr-org|<that org's address>` as actor. When it acts for a person, it names them by
  `<issuer>|<subject>` in the payload (trusted for org-level actions only).
- **Unlinking** (`POST /links/{id}/revoke`, either side) removes the link's
  tuples and connections in one transaction; the linked org is refused at once.

## People from another org, open membership

- **Invite them** (D52): every org uses the same identity provider, so a
  person from another org is invited by email and is an ordinary member
  (groups, relations, directory, assignments, removal). For a partner who
  should see only one project, create a dedicated org for it.
- **Open membership** (`org.Membership.set_policy {open, groups}`, needs
  `org:members:admin` and `access:admin` on each group): any person of the
  org's issuer who signs in with a verified email becomes a member in
  `groups`, through the same `invite` and `activate` events. A removed or
  suspended member stays refused. For service and community orgs.
- Removing or suspending a member ends their access at once, open SSE streams
  included (`tgzr.access_revoked`).

## Permissions and bindings

Modules keep declaring permissions as `ns:action` on commands, queries and
aggregates. `Module(permissions=...)` **binds** each permission to the
relations granting it, per object type (above). An org admin overrides a
binding with `access.Binding.set {permission, bindings}` and goes back with
`access.Binding.reset`. `org:self#admin` grants everything regardless.

A module's object types (`access_types=`) decide who manages their objects:

- A binding of a type other than `org` may name **org relations**, written
  `org:self#<relation>`: their holders have the permission on every object of
  that type (`{"storage:storage": ["org:self#storage:manager"]}`).
- A module may bind **another module's permission** only on its own object
  types. The storage module binds `access:read` and `access:admin` on
  `storage:storage` to `org:self#storage:manager`, so storage managers list
  and grant who uses each storage; the built-in `access` module does the same
  on `secret` for `secrets:manager`. Without such a binding, only org admins
  read or grant the tuples on a module's objects.

### No roles (V3-D84)

- The **relations on the object** decide, always (`Org.decide`). Org-level
  permissions are checked on `org:self` and granted through relations on
  `org`: the built-in `admin`, `member`, `reactor`, `reactor_host`, and the
  relations modules declare (`OrgRelationRef`, `org:self#storage:manager@...`).
  Built in: `org:members_manager`, `org:services_manager`, `secrets:manager`,
  `terms:manager`; in modules: `storage:manager`, `directory:editor`,
  `messages:ui_sender`, `messages:manager`, `talky:manager`. Nobody holds them
  by default.
- `org:self#member` takes users, groups, `*` (every member user) and
  services: a service is a member only by an explicit
  `org:self#member@service:<client id>`.
- Members read no secret by default (`secrets:read` is for admins and
  `secrets:manager`).
- A refused check waits for the closure index to see the log before refusing
  (read-your-writes): acting on an entity just created, or right after a
  grant, works without waiting by hand.
- Groups are stored tuples (`group:compositors#member@user:<iss>|<sub>`,
  nesting allowed), so `access.who`, mentions and `group_member_ids` see every
  membership. Invitations and the join policy carry `groups`, written at the
  member's activation.
- `TGZR_ORG_ACCESS_SEED` (default `org:self#member@*` and
  `org:self#admin@group:admins#member`) writes each tuple once.
- Root entities are containers ("Projects", "Forums"): grant several items at
  once by putting them under one entity and granting on it.
- System principals (reactions, maintenance) have their own permissions only:
  reactions keep `ns:*` on their module.

## Checking: `on=` and row filters

The buses check **one** permission on **one** object before the handler:
`on=` names it (default `org:self`). A string, or a callable
`(ctx, payload, aggregate_id) -> str` that must not load anything (the check
runs before anything is read, so a refusal does not tell whether the aggregate
exists). For a creating command, check on the parent:

```python
def _parent_on(ctx, payload, aggregate_id):
    return f"entity:{payload.parent_id}" if payload.parent_id else "org:self"
```

**Handlers do not add their own checks.** Queries over many entities filter
rows with `QueryCtx.visible(col, permission)`: a WHERE clause (true for role
holders and org admins, otherwise one indexed probe of the closure per row):

```python
from sqlalchemy import select
from tgzr.orgs.org.modules import QueryCtx


@module.query(contract.board, permission="tasks:read", projections=("tasks.board", "entities.tree"))
def board(ctx: QueryCtx, params):
    t = entities_tree
    q = select(t.c.id, t.c.code).where(t.c.type == "task", ctx.visible(t.c.id, "tasks:read"))
    return [dict(r._mapping) for r in ctx.conn.execute(q)]
```

Declare `projections=` with `entities.tree` when you join the tree, so
`min_position` waits for it too.

## Events and SSE

`GET /events` and `GET /events/stream` return an event when the caller may
may use its read permission on `org:self` and the permission is bound on `org`
only (a directory event), or, when relations grant the
type's read permission, may use it on the event's access object
(`entity:<id>`). Give extension aggregates `access_object() ->
f"entity:{self.id}"`, so a member of shot A never receives shot B's events.

## Explaining a refusal

A refused command or query answers `403 permission_denied` with `permission`,
`object` and a `detail` written for a person ("tasks:write is needed on
entity:8c0e: it is granted by contributor on entity"). UIs ask before
showing a control (`POST /queries {"query": "access.check", "params":
{"permission": ..., "object": ...}}`) or try and show the refusal; they never
guess. `access.who {object}` lists who holds what, direct and inherited.
`GET /me` lists the caller's groups and relations on `org:self`.

## Testing

- Create entities with a system principal, grant tuples, then call
  `org.catch_up()`: the closure index is a projection (kept with the tree, in
  the same transaction).
- Build a user principal to exercise relations (it carries no permissions):
  `Principal(issuer=..., subject="bob", app="test")`.
- Run on SQLite and PostgreSQL (the `config` fixture of the org tests).

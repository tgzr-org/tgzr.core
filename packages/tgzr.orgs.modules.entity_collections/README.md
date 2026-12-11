# tgzr.orgs.modules.entity_collections

A [tgzr.orgs.org](../tgzr.orgs.org) module: **entity collections** and **entity views**
(V3-D66, `entity-collections.md` in `tgzr.pm.claude`).

- **A collection** is an ordered, typed list of chosen entities, bound to an entity (its
  root). Each entity of the root's subtree sees it, and may add, remove and move members, and
  set the collection's and each member's attributes, for itself and its subtree. What an entity
  sees is folded from the root down, like settings.
- **A view** is a saved search: its criteria are applied below the entity it is seen from
  (a view of "shots in lighting" on a project gives each sequence its own shots). Its columns
  show and edit data owned elsewhere: the entity, its attributes, its settings, a collection's
  member attributes. Membership of a view is never an event.
- **Collection types come from modules**, declared in their contracts
  (`EntityCollectionType[Attributes, Member]`) and contributed to `entity_collections.types`.
  This module ships `basic`: any entity type, a member `status` (`todo`, `in_progress`, `done`,
  `cancel`) and `notes`.
- Every member's client gets the Entity Collections app
  (`tgzr.edge.nice_apps.entity_collections`); client code uses `tgzr.libs.entity_collections`.

Contract-first (V3-D10): the base install is `contract.py` and `fold.py` (Python 3.10 and up,
they also run inside native apps); the org installs `tgzr.orgs.modules.entity_collections[org]`.

## What it provides

Namespace `entity_collections`, publisher `platform`, org module API `>=2.3,<3`.

**Aggregates** (read permission `entity_collections:read`; every event's access object is an
entity: the root, or the level's entity):

| Command | Events | On |
|---|---|---|
| `EntityCollection.create {type, root_id, name, description, attributes, members}` | `EntityCollection.Created` | the root |
| `EntityCollection.rename {name, description}` | `EntityCollection.Renamed` | the root |
| `EntityCollection.delete {}` | `EntityCollection.Deleted` | the root |
| `Level.change {collection_id, entity_id, operations}` | `Level.AttributesSet`, `AttributesUnset`, `MembersAdded`, `MembersRemoved`, `MembersMoved`, `MemberAttributesSet`, `MemberAttributesUnset` (one per run of one kind) | the level's entity |
| `EntityView.create {root_id, name, description, criteria, columns, group_by}` | `EntityView.Created` | the root |
| `EntityView.rename`, `set_criteria`, `set_columns`, `set_group_by`, `delete` | `Renamed`, `CriteriaChanged`, `ColumnsChanged`, `GroupByChanged`, `Deleted` | the root |

Every command needs `entity_collections:write` (editor) on its entity. Refusals carry a stable
`reason` (`contract.REASONS`): `entity_type_not_accepted`, `member_outside_root`,
`already_member`, `not_a_member`...

**Queries:** `entity_collections.types`, `list {entity_id, kind, containing, type, scope}`,
`contents {collection_id, entity_id}`, `levels {collection_id, entity_id}`,
`level_history {collection_id, entity_id}`,
`view_contents {view_id, entity_id}`, `view_table {view_id, entity_id, columns?, group_by?}`.

**Permissions:** `entity_collections:read` (entity viewers, org members),
`entity_collections:write` (entity editors).

## Adding a collection type

```python
# dailies/contract.py (imports without the org)
class Review(BaseModel):
    due: date | None = None
    reviewer: str = ""


class ReviewItem(BaseModel):
    status: Literal["todo", "ok", "retake"] = "todo"
    note: str = ""


review = EntityCollectionType[Review, ReviewItem]("dailies.review", title="Review", accepts=("shot", "asset"))

# dailies/server.py
module = Module(
    namespace="dailies",
    version=__version__,
    publisher="acme",
    org_api=">=2.3,<3",
    requires=("entity_collections",),
    contributes={"entity_collections.types": [contract.review]},
)
```

Every field of both models needs a default. Callers import `review` from the contract and get
typed contents through `tgzr.libs.entity_collections`.

---
name: tgzr-entity-collections
description: Use tgzr entity collections and entity views (V3-D66), or write a collection type. Use when an app, a script, a native app, a DCC plugin or a reactor reads or edits an ordered list of entities bound to an entity (a review, a delivery, a playlist; EntityCollections, EntityCollectionsService, cols.get, cols.edit), reads a saved search seen from an entity (EntityViews, EntityViewCriteria, views.get, views.table), declares a collection type in a module contract (EntityCollectionType[Attributes, Member], contributed to entity_collections.types), reacts to collection events (MembersAdded, AttributesSet... with reactor.on and the event class), or tests code using them (tgzr.libs.entity_collections.testing.FakeOrg).
---

# Entity collections and views for tgzr

| Package | Role |
|---|---|
| `tgzr.orgs.modules.entity_collections` | the org module: commands, events, queries, the `types` extension point, the `basic` type; its contract and fold import without the org (Python 3.10+) |
| `tgzr.libs.entity_collections` | clients, no UI, Python 3.10+: `EntityCollections`, `EntityViews`, their services, `testing`; ships this skill |
| `tgzr.edge.nice_apps.entity_collections` | the Collections app (every member's desktop) |

## Two concepts, unlinked

- **A collection** is an ordered, typed list of chosen entities, **bound to an entity** (its
  root). Members are in the root's subtree. **Each entity of the subtree is a level**: it may
  add, remove and move members, and set the collection's attributes and each member's
  attributes, for itself and its subtree. What an entity sees is folded from the root down
  (like settings: per field, the lowest level wins).
- **A view** is a saved search (`EntityViewCriteria`: type, status, text, attribute filters,
  depth, `in_collections`, `order_by`), **applied below the entity it is seen from**: one view
  on a project gives each sequence its own shots. Its columns show and edit data owned
  elsewhere (the entity, its attributes, its settings, a collection's member attributes).
- Keeping a collection in step with a view is **a reactor's job**: they never link.

## Reading and editing (blocking: from a thread in a NiceApp)

```python
from dailies.contract import review  # EntityCollectionType[Review, ReviewItem]
from tgzr.libs.entity_collections import EntityCollections, EntityViews

cols = EntityCollections(session)  # or current.service(EntityCollectionsService)
week50 = cols.create(review, on=project_id, name="Week 50", members=[sh010, sh020])
week50 = cols.ref(review, collection_id)  # a bare id: typed, checked when read

contents = cols.get(week50, at=shot_id)  # always seen from an entity
contents.attributes.reviewer  # the type's models
for m in contents:  # members in order
    m.entity.code, m.attributes.status, m.sources["status"].label, m.added_by.label

with cols.edit(week50, at=seq_id) as e:  # ONE command at the block's end; none on error
    e.add(sh030, before=sh020)  # after=, first=True; default: the end
    e.remove(sh010)
    e.move(sh040, first=True)
    e.order = [sh020, sh030, sh040]  # exactly the members seen; the fewest moves
    e.attributes.reviewer = "dee"  # only assigned fields are sent
    e[sh020].status = "ok"
    e.unset_member_attributes(sh020, "note")  # back to the level above
```

- **Anchors, never indexes**: an index would break as soon as a level above changes. A move
  whose anchor disappears above puts the member at the end (reported in
  `contents.ignored`).
- A removed member re-added later **gets its attributes back**. Archived members, and members
  moved out of the root's subtree, are hidden while they are.
- `cols.get_untyped(id, at=...)` gives `dict` attributes for generic tools.

```python
from tgzr.orgs.modules.entity_collections.contract import EntityColumn, EntityViewCriteria, SettingsColumn

views = EntityViews(session)
retakes = views.create(
    on=project_id,
    name="Retakes",
    criteria=EntityViewCriteria(
        type="shot", in_collections=[review.members_where(week50, status="retake")], order_by=["collection"]
    ),
    columns=[SettingsColumn(key="dailies.shot", field="fps")],
)
views.get(retakes, at=seq_id)  # a sequence of EntityRow below seq_id
views.table(retakes, at=seq_id)  # rows of cells: value, source, editable
views.set_group_by(retakes, [EntityColumn(field="type")])  # the view's default grouping
views.table(retakes, at=seq_id, group_by=[])  # grouped otherwise (here: not grouped)
views.table(retakes, at=seq_id, columns=[EntityColumn(field="path")])  # other columns: shown_columns
```

- **Columns** (and `group_by`, which takes the same kinds): `EntityColumn` (`code`, `name`,
  `type`, `status`, `path`: the readable path, read-only), `AttributeColumn`, `SettingsColumn`,
  `CollectionColumn`. Grouped, each table row has `groups` (one cell per `grouped_by` column)
  and the rows are ordered by them, outermost first (empty values last), the view's order
  within a group. At most 5 levels.

- A source collection must be bound to the view's root or above (`SourceNotVisible`). It is
  folded **at the entity the view is seen from**.
- `members_where` checks field names and values against the type's model.

## Errors

All are `EntityCollectionError` with the org's `reason`: `EntityTypeNotAccepted`,
`MemberOutsideRoot`, `AlreadyMember`, `NotAMember` (also `anchor_not_a_member`),
`OrderMismatch`, `UnknownEntityCollectionType` (install the module providing it),
`WrongEntityCollectionType`, `EntityCollectionNotFound`, `EntityViewNotFound`,
`SourceNotVisible`, `ViewTooLarge`. Others (`name_taken`, `invalid_value`, `unknown_field`,
`too_many_members`, `level_outside_root`, `unknown_entity`) are the base class with their reason.

Limits: 1,000 operations per command, 10,000 members, 10,000 view results. Names are unique
on their root, without case.

## Writing a collection type

```python
# your module's contract.py: imports without the org (V3-D10)
class Review(BaseModel):
    reviewer: str = ""  # every field needs a default
    round: int = 1


class ReviewItem(BaseModel):
    status: Literal["todo", "ok", "retake"] = "todo"
    note: str = ""


review = EntityCollectionType[Review, ReviewItem]("dailies.review", title="Review", accepts=("shot", "asset"))

# server.py
module = Module(
    ...,
    org_api=">=2.3,<3",
    requires=("entity_collections",),
    contributes={"entity_collections.types": [contract.review]},
)
```

- The name starts with your module's namespace. `accepts=()` takes any entity type.
- `entity_collections.basic` (any entity, member `status` todo/in_progress/done/cancel and
  `notes`) is always installed.
- A collection whose type's module is uninstalled stays readable (raw values) but is
  read-only.

## Reactors

```python
from tgzr.orgs.modules.entity_collections import contract as ec


@reactor.on(ec.MembersAdded, needs=["entity_collections:read"])
def notify(ctx, event: ec.MembersAdded) -> None:  # typed: the rule gets the class
    if event.collection_type != review.name:
        raise Skip()
    contents = EntityCollections(ctx.session).get(review.ref(event.collection_id), at=event.entity_id)
```

Level events (`AttributesSet`, `AttributesUnset`, `MembersAdded`, `MembersRemoved`,
`MembersMoved`, `MemberAttributesSet`, `MemberAttributesUnset`) carry `collection_id`,
`collection_type`, `root_id` and `entity_id` (the level); one command gives one event per run
of operations of one kind. `ec.typed_attributes(event, review)` reads `AttributesSet.values`
with the type's model. In a client, `tgzr.orgs.contract.typed(stored, cls)` reads a
`StoredEvent` into its class.

## Tests

```python
from tgzr.libs.entity_collections.testing import FakeOrg

org = FakeOrg(types=[review])
px = org.add("project", "PX")
sh010 = org.add("shot", "SH010", org.add("episode", "EP01", px), status="lighting")
cols = EntityCollections(org)  # the same fold and refusals as the org
```

`collections.level_history(ref, at=level)` lists every change made at one level, oldest first,
with who made it and when (`LevelChange`: `at`, `by`, `by_name`, `kind`, `data`), read from the
org's log.

`FakeOrg` models no permissions, no settings columns, no `view_table` and no `level_history`.

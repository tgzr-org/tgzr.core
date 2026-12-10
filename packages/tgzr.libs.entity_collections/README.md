# tgzr.libs.entity_collections

Entity collections and entity views on clients (V3-D66), over an org session: scripts, native
apps, DCCs, reactors and NiceApps. The org side is
[tgzr.orgs.modules.entity_collections](../tgzr.orgs.modules.entity_collections).

Blocking, Python 3.10 and up, no UI toolkit. In a NiceApp, call it from a thread
(`run.io_bound`).

## Collections

```python
from dailies.contract import review  # an EntityCollectionType[Review, ReviewItem]
from tgzr.libs.entity_collections import EntityCollections

cols = EntityCollections(session)
week50 = cols.create(review, on=project_id, name="Week 50", members=[sh010, sh020])

contents = cols.get(week50, at=shot_id)  # seen from an entity: its root or below
contents.attributes.reviewer
for m in contents:
    print(m.entity.code, m.attributes.status, m.sources)

with cols.edit(week50, at=seq_id) as e:  # one `change` command, sent at the end
    e.add(sh030, before=sh020)
    e.remove(sh010)
    e.order = [sh030, sh020]  # exactly the members seen: the fewest moves
    e.attributes.reviewer = "dee"
    e[sh020].status = "ok"
    e.unset_member_attributes(sh020, "note")  # back to the level above

cols.list(at=shot_id, type=review, containing=sh010)
ref = cols.ref(review, collection_id)  # a typed ref from a bare id
```

## Views

```python
from tgzr.libs.entity_collections import EntityViews
from tgzr.orgs.modules.entity_collections.contract import EntityViewCriteria

views = EntityViews(session)
retakes = views.create(
    on=project_id,
    name="Retakes",
    criteria=EntityViewCriteria(type="shot", in_collections=[review.members_where(week50, status="retake")]),
)
for entity in views.get(retakes, at=seq_id):  # the entities below seq_id passing the criteria
    print(entity.code)
views.table(retakes, at=seq_id)  # with its columns' values
```

## Errors

All are `EntityCollectionError` (with the org's `reason`): `EntityTypeNotAccepted`,
`MemberOutsideRoot`, `AlreadyMember`, `NotAMember`, `OrderMismatch`,
`UnknownEntityCollectionType`, `WrongEntityCollectionType`, `EntityCollectionNotFound`,
`EntityViewNotFound`, `SourceNotVisible`, `ViewTooLarge`.

## Services

`EntityCollectionsService` and `EntityViewsService`, provided by this package's service package
(entry point `tgzr.edge.services`) with the provider's org session:
`current.service(EntityCollectionsService)` in a script or a native app.

## Tests

`tgzr.libs.entity_collections.testing.FakeOrg` answers the module's commands and queries in
memory, with the same fold and refusals, for a collection type's own tests:

```python
org = FakeOrg(types=[review])
px = org.add("project", "PX")
sh010 = org.add("shot", "SH010", org.add("episode", "EP01", px))
cols = EntityCollections(org)
```

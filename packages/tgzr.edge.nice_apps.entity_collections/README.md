# tgzr.edge.nice_apps.entity_collections

The Entity Collections app for `tgzr.edge.nice_client` (V3-D66): collections and views, each
seen from an entity. The org module
[tgzr.orgs.modules.entity_collections](../tgzr.orgs.modules.entity_collections) gives it to
every member.

- **The list** (`/`): the collections and views the current context sees (bound to it or
  above; "Also bound below"), by collection type, holding an entity; New collection, New view.
- **A collection** (`/collection/{id}?at=`): its attributes and members as the entity sees them,
  where each value comes from, Set here and Reset to inherited, drag to reorder, add and remove
  at that level, its levels.
- **A view** (`/view/{id}?at=`): its table; cells write where their data lives (the entity, its
  settings, a collection at the entity the view is seen from); its columns.
- **Actions** (V3-D58): Add to collection..., Remove from collection..., Collections containing
  this, Views showing this (the entity browser, the Context page); Make collection... and Add to
  collection... on a view; Rename... and Delete... on both.
- **Action contexts** for other packages: `entity_collections.collection_menu`
  (`EntityCollectionAt`), `entity_collections.view_menu` (`EntityViewAt`),
  `entity_collections.member_menu` (`MemberAt`); the items come from
  `tgzr.libs.entity_collections`.
- **Tiles** (V3-D65): a collection and a view on the home screen, offered in their menus.
- **Services:** `EntityCollectionsService` and `EntityViewsService` in the client, cached until
  the org's events change what they read.

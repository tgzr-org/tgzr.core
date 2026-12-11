# tgzr.edge.nice_apps.entity_collections

The Collections app for `tgzr.edge.nice_client` (V3-D66): collections and views, each
seen from an entity. The org module
[tgzr.orgs.modules.entity_collections](../tgzr.orgs.modules.entity_collections) gives it to
every member.

- **Quick Access** (`/`, the app's first page): the collections and the views the current
  context sees (bound to it or above), side by side; a column's title opens its page, a row
  its collection or view. On it and on the two pages below, "Seen from" is the path of the
  entity in the address (`?at=<entity id>`; absent: the client's context), as `EntityPath`: a
  code or a child picked there goes to the page's address for it (the context stays).
- **The collections** (`/collections`) and **the views** (`/views`): also bound below, by
  collection type (collections), holding an entity; the filters are in the URL
  (`?below=1&type=<collection type>&holding=<entity id>`, so Back returns to them); New
  (small, beside the page's title) opens New collection or New view (bound to the page's entity, or to
  another entity picked by walking the path in their title).
- **A collection** (`/collection/{id}?at=`): its attributes and members as the entity sees them
  (each with its entity type's icon and its path, code or name: Path / Code / Name, kept per
  user in the user document `member_display`),
  where each value comes from, Set here and Reset to inherited, drag to reorder, add and remove
  at that level, its levels.
- **A view** (`/view/{id}?at=`): its description and properties (types, text, status, depth,
  attribute filters, source collections, order) under its name (a collection's page shows its
  description the same way); "seen from" the entity's path (`EntityPath`: a code goes up
  to it, a `/` lists the children of the code before it, to go across or down; not above the
  view's root; the collection page has it too); its table, group
  headers folding and unfolding on click; cells write where their data lives (the entity, its
  settings, a collection at the entity the view is seen from; clicking a collection cell of a
  non-member asks to add it). **Columns** (drag to reorder; the
  entity's `path` is one; a collection column is picked among the collections visible from the
  view's root, then one of its type's member fields; headed `<collection>.<field>`) and
  **Group by** (the same kinds, nested, outermost first): Apply keeps them for you only (the
  user document `view_layouts`; a `*` badge on the button), **Save as view default** in
  the dialog sets them on the view for everyone, **Revert to default** drops yours.
- **Actions** (V3-D58): Add to collection..., Remove from collection..., Collections containing
  this, Views showing this (the entity browser, the Context page); Make collection... and Add to
  collection... on a view; Rename... and Delete... on both.
- **Action contexts** for other packages: `entity_collections.collection_menu`
  (`EntityCollectionAt`), `entity_collections.view_menu` (`EntityViewAt`),
  `entity_collections.member_menu` (`MemberAt`); the items come from
  `tgzr.libs.entity_collections`. `entity_collections.member_entity` (`EntityRef`): the
  member's entity, for actions written for an entity; they follow in the same ⋮ menu (Show in
  Entity Browser, Browse Files).
- **Tiles** (V3-D65): a collection and a view on the home screen, offered in their menus.
- **Services:** `EntityCollectionsService` and `EntityViewsService` in the client, cached until
  the org's events change what they read.

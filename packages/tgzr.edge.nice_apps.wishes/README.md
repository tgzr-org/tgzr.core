# tgzr.edge.nice_apps.wishes

**Wishes**, an app for [tgzr.edge.nice_client](../tgzr.edge.nice_client): propose ideas, discuss them,
and upvote them with your trust (V3-D89). The [wishes](../tgzr.orgs.modules.wishes) module deploys it.

- **Several wishlists** are possible: the page shows them all, each wish with the name of its list,
  or the one chosen in its title. Org admins, and the editors of the group of wishlists, create
  them there; a wishlist is an entity, so its access, statuses and settings are set like those of
  any other. The group gives them all the same at once.
- **The list** ranks the open wishes by the trust spent on them, with a search and a filter by
  status; the number of people shows their names. A new wish has a title and a pitch in markdown;
  while you write it, the ones that look the same are listed.
- **A wish** shows its pitch, its status, who proposed it and who trusted it. **Upvote**
  spends trust ([Boost & Trust](../tgzr.edge.nice_apps.points) asks how much), and
  [Talky](../tgzr.edge.nice_apps.talky)'s **Talk about this** opens its conversation.
- **Moderation** (in the left drawer), for the moderators of a list, is a table of the wishes of a status: change a status in
  it, edit, or merge duplicates. The bell counts the new wishes and opens this page.
- The author and the people who upvoted a wish are told when its status changes.
- A widget, `widget:wishes:top`, shows the first wishes of all the lists, those the user trusted in color.

The app does not open without a points org, and says so. When the points org does not answer, the
list stays readable and upvotes are paused. A vote paid but not counted (the client was closed)
counts at the next connection.

## Adding actions

The toolbar of a wish's page is the action context `wishes.wish` (V3-D58); its item is the wish's
`EntityRef`.

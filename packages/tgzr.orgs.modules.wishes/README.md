# tgzr.orgs.modules.wishes

A first-party [tgzr.orgs.org](../tgzr.orgs.org) module: **the org's wishlists** (V3-D89), with its app
`tgzr.edge.nice_apps.wishes`, deployed to every member.

- A **wishlist** is an entity of type `wishlist`. There may be several, each with its own access and
  settings; the app creates them, and so does the Entity Browser.
- They are in a **group**, an entity of type `wishlists` at the top of the tree, which the app creates
  with the first one. What is granted or set on the group goes for all its lists: its editors
  create wishlists and moderate them all. A wishlist can be more open than its group, never less.
- Whoever may write in a wishlist (`contributor`) proposes wishes in it. **Moderators** (org admins,
  holders of `org:self#wishes:moderator`, and the `editor`s of that wishlist) accept a wish, follow it up, decline it with a reason, or merge a
  duplicate into the wish that is kept.
- The **status** of a wish is its entity's ([status](../tgzr.orgs.modules.status)). This module brings
  the scheme `wishes`: proposed, accepted, planned, in progress, done, declined. The settings key
  `status.scheme` gives a wishlist another one. The first status is a new wish's.
- An upvote spends **trust** in the org's points org ([points_client](../tgzr.orgs.modules.points_client)):
  there are no free votes, one person may upvote a wish several times, and trust that was spent
  does not come back. The rank of a wish is the trust spent on it.
- A vote is prepared, paid, then confirmed with the receipt. A paid vote always counts, even when
  the wish was closed or merged in between.
- Each wish is an entity (type `wish`, under its wishlist), so it has a
  [Talky](../tgzr.orgs.modules.talky) conversation from the moment it is proposed, and moves to
  another wishlist like any entity.

The settings key `wishes.rules`, on a wishlist, on their group, or on the org: `min_vote`, the
smallest upvote (10 by default), and `voting`, the statuses in which a wish can be upvoted
(accepted, planned and in progress by default).

The org installs `tgzr.orgs.modules.wishes[org]`.

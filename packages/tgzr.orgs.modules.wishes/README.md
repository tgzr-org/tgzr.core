# tgzr.orgs.modules.wishes

A first-party [tgzr.orgs.org](../tgzr.orgs.org) module: **the org's wishlist** (V3-D89), with its app
`tgzr.edge.nice_apps.wishes`, deployed to every member.

- Any member proposes a wish. **Moderators** (org admins, and holders of
  `org:self#wishes:moderator`) accept it, follow it up, decline it with a reason, or merge a
  duplicate into the wish that is kept.
- Statuses: proposed, accepted, planned, in progress, done, declined. A wish is upvoted while it
  is **accepted**, **planned** or **in progress**.
- An upvote spends **trust** in the org's points org ([points_client](../tgzr.orgs.modules.points_client)):
  there are no free votes, one person may upvote a wish several times, and trust that was spent
  does not come back. The rank of a wish is the trust spent on it.
- A vote is prepared, paid, then confirmed with the receipt. A paid vote always counts, even when
  the wish was closed or merged in between.
- Each wish is an entity (type `wish`, under the org's one `wishlist`), so it has a
  [Talky](../tgzr.orgs.modules.talky) conversation, from the moment it is proposed.

An org admin opens the wishlist in the app, which also lets every member write in its conversations.

The smallest upvote is the settings key `wishes.rules` (`min_vote`, 10 by default).

The org installs `tgzr.orgs.modules.wishes[org]`.

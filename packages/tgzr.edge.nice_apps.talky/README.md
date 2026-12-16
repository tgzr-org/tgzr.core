# tgzr.edge.nice_apps.talky

A NiceApp (client API 3.6) for the org's [talky module](../tgzr.orgs.modules.talky): **Talky,
conversations about entities** (V3-D76), deployed to every member by the module.

- **"Talk about…"**, an action on every entity item (V3-D58): it opens the entity's conversation
  in the right drawer. When the entity has none, the closest ancestor's conversation the member
  may read is shown, with an offer to start one on the entity itself.
- **The panel:** the timeline (authors with a presence dot, markdown with mention chips, images,
  reply quotes, reactions, thread links), a "New" line at the first unread message, who is
  typing, and the composer: mentions (`@` people and groups, `@here`, `#` entities), emoji,
  images (after agreeing to the terms of use, when the entity allows them), replies and threads.
- **Drafts** stay on this computer, in the app's folder, for 30 days.
- **Notifications** for new mentions, while the client runs.
- **Action contexts** other packages add to: `talky.composer` (a toolbar beside the message box,
  item: `ConversationRef`) and `talky.message` (a message's menu, item:
  `MessageRef`).

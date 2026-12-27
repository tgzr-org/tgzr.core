# tgzr.edge.nice_apps.talky

A NiceApp (client API 4) for the org's [talky module](../tgzr.orgs.modules.talky): **Talky,
conversations about entities** (V3-D76), deployed to every member by the module.

- **"Talk about this"**, an action on every entity item (V3-D58): it opens the entity's conversation
  in the right drawer. When the entity has none, the closest ancestor's conversation the member
  may read is shown, with an offer to start one on the entity itself.
- **The panel:** the timeline (authors with an avatar and a presence dot; a member's messages
  within a minute under one header, their time on hover; "5 min ago" for a day; a click on a
  name or a member chip mentions them; a quote's original flashes when the quote is clicked; markdown with mention chips, images,
  reply quotes, reactions, thread links), a "New" line at the first unread message, who is
  typing, and the composer: mentions (`@` people and groups, `@here`, `#` entities), emoji,
  images (after agreeing to the terms of use, when the entity allows them), replies and threads.
- **The pages:** `/` the conversations the member follows, newest activity first, with their
  unread messages and mentions; `/mentions` the messages that mention the member; `/c/{entity}`
  a conversation's large view: hovering a message offers 👍 ✅ 🙏 ❌, reply and open thread; the
  thread shows beside the timeline, resizable, with the message box on its side (`?m=<message>` shows a message,
  `?t=<message>` opens its thread). "Copy link" in a message's menu copies its large view's link.
- **Preferences** (`/preferences`, a user document): the hover actions, on by default.
- **Read markers** move when the member looks at the messages: in the large view as they show,
  in the panel when the pointer enters it or the member sends.
- **Drafts** stay on this computer, in the app's folder, for 30 days.
- **Notifications** for new mentions, while the client runs.
- **Action contexts** other packages add to: `talky.composer` (a toolbar beside the message box,
  item: `ConversationRef`), `talky.conversation` (the menu beside the title, item:
  `ConversationRef`; Talky puts "Show in Entity Browser" there), `talky.entity` (the menu of an
  entity named in a message, item: `EntityRef`), `talky.message` (a message's menu, item: `MessageRef`) and `talky.message_hover`
  (the icons beside a message under the pointer, same item).

## Avatars, presence and tiles

- Authors' pictures come from the org's `avatar` module (V3-D81); no picture: their initial on a
  color of their own.
- Presence dots and member chips are green (online), amber (focused) or grey (offline or hidden),
  from the client's live channel (V3-D82). Members choose their mode, and silence notifications, in
  the header's user card: Talky has no switch of its own.
- An entity named in a message opens its actions (`talky.entity`) in a menu dropping from its chip.
- The title menu (`talky.conversation`) offers "Show in Entity Browser" and "Add to Home Screen": a
  conversation tile that opens the full view and counts unread mentions there.

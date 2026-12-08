# tgzr.edge.nice_apps.messages

A NiceApp (client API 3) for the org's [messages module](../tgzr.orgs.modules.messages)
(V3-D45). The module deploys it to every member (`edge_requirements`).

- **Inbox** (`/apps/messages`): the list on the left, the selected message on the right
  (drag the bar between them). A search box (sender, subject, body), an advanced search (a
  form of `MessageFilter`: from, subject, body, tags, category, entity), *Unread only*,
  *Archived*, *By category*. Opening a message marks it read; Reply, Mark read / unread,
  Category (your own folders), Archive. A message's entity is a dropdown (its type's icon and
  path) with the actions of the `messages.entity` context (the Entity Browser's Make current and
  Show in Entity Browser); an entity mentioned in its body becomes your context in one click.
- **Outbox** (`/outbox`): what you sent, read-only, with, per recipient, when it was delivered
  and first read.
- **Settings** (`/settings`, a user document): an icon and a color per category, and whether
  its unread count shows in the header; what the mini inbox shows (a saved search, folded
  until opened), desktop notifications.
- **Header**: the unread count of each category you chose, on every page, live; a click opens
  the inbox on that category (`/apps/messages?category=<name>`).
- **Widget** `widget:messages:unread`: the unread count, of all messages or of one category.
- **Mini inbox**: a tab in the right drawer, on every page.
- **Service** `MessageService`: other apps send, or open the compose dialog prefilled:

  ```python
  from tgzr.edge.nice_apps.messages.service import MessageService

  messages = app.require(MessageService)
  await run.io_bound(messages.get().send, ["group:layout"], "Render done", "SH010 is rendered")
  await messages.get().compose(to=["member:42"], subject="Notes on SH010", entity_id=shot_id)
  ```

The counts and lists follow the org's events (`@app.on_org_events("messages.Delivery")`): a
new message, or one read on another machine, shows at once, without polling.

Bodies are markdown with mentions (`@` people and groups, `#` entities), shown sanitized. A
body sent by an app or a service may be a remote UI: its actions ask you before they run.

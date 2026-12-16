# tgzr.orgs.modules.talky

A first-party [tgzr.orgs.org](../tgzr.orgs.org) module: **Talky, conversations about entities**
(V3-D76), with its desktop app `tgzr.edge.nice_apps.talky` deployed to every member through
`edge_requirements`.

- Each entity has at most one conversation. Its first message starts it, and starting one needs
  `talky:create` (contributors). Reading follows the entity (`talky:read`, viewers); posting,
  reacting and following need `talky:post` (contributors).
- Messages are markdown with mention tokens: members, groups, entities and `@here` (the
  followers, `talky:here`). A mention notifies only members who may read the conversation.
  Replies quote their source; threads have one level.
- Each message is its own data subject (`talky-message:<id>`). Deleting it, a moderator's prune
  (`talky:moderate`, managers) and the org's retention age (`talky.retention`, 183 days by
  default) erase its key: the text, mentions and images can no longer be read.
- Images are org blobs uploaded for the purpose `talky.attachments` on the conversation's entity
  (V3-D79). Attaching one needs the member's agreement to the terms `uploaded_images` (V3-D78),
  and the cascading entity setting `talky.attachments` can turn images off.
- Typing indicators go through the live topic `talky.typing` (V3-D77).
- `attention` (the desktop badge): unread mentions.

```python
from tgzr.orgs.modules.talky import contract as talky

info = session.query(talky.conversation_for, {"entity_id": shot_id})
session.command(talky.post, talky.PostMessage(entity_id=shot_id, body="Looks good @[Ann](member:42)"))
rows = session.query(talky.timeline, {"entity_id": info.entity_id or shot_id})
```

The org installs `tgzr.orgs.modules.talky[org]`.

# tgzr.orgs.modules.messages

A first-party [tgzr.orgs.org](../tgzr.orgs.org) module: **messages between the members of an
org** (V3-D45), with its desktop app [tgzr.edge.nice_apps.messages](../tgzr.edge.nice_apps.messages)
deployed to every member through `edge_requirements`.

- A message is sent once (`messages.Message`, the sender's copy) and delivered to each recipient
  (`messages.Delivery`, their own copy). Recipients are members and groups; a group is expanded
  when the message is sent.
- Each copy's subject and body are personal data of its owner (encrypted for them, erased with
  them); each copy's events are readable by its owner only (`user:<member>`).
- A recipient marks a message read or unread, files it in a category of their own, archives it.
  Archived messages never count as unread. The sender sees, per recipient, when it was delivered
  and first read, nothing else.
- Members send markdown; a **remote UI** body needs `messages:send_ui` (apps and services), and
  its actions ask the reader before running.
- `attention` (the desktop badge): unread messages, not archived.

```python
from tgzr.orgs.modules.messages import contract as messages

session.command(messages.send, messages.SendMessage(to=["member:42", "group:layout"], subject="Hi", body="Hello"))
rows = session.query(messages.inbox, messages.InboxParams(filter=messages.MessageFilter(unread_only=True)))
```

The org installs `tgzr.orgs.modules.messages[org]`.

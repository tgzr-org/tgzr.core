# tgzr.orgs.modules.community

A first-party [tgzr.orgs.org](../tgzr.orgs.org) module that configures an org
for a community. It has no commands, queries or events of its own. It brings:

- the [messages](../tgzr.orgs.modules.messages) and [talky](../tgzr.orgs.modules.talky)
  modules, installed with it (it depends on them);
- the NiceApps that every member's desktop client (`tgzr.edge.nice_client`)
  installs, through its edge requirements: the home screen, the App Drawer, the org
  connections, the hub and the message of the day widget.

Namespace `community`, publisher `platform` (first-party, like
[directory](../tgzr.orgs.modules.directory) and [tasks](../tgzr.orgs.modules.tasks)).

Install it in an org project like any module:

```bash
uv run tgzr.orgs.org modules install tgzr.orgs.modules.community
```

Messages and Talky need no install of their own: this adds all three modules, or none.

It is versioned in lockstep with the rest of tgzr.core (the repository's git
tag, through hatch-vcs).

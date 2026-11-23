# tgzr.orgs.modules.community

A first-party [tgzr.orgs.org](../tgzr.orgs.org) module that configures an org
for a community: it adds no commands, queries or events, only the NiceApps that
every member's desktop client (`tgzr.edge.nice_client`) installs, through its
edge requirements.

Namespace `community`, publisher `platform` (first-party, like
[directory](../tgzr.orgs.modules.directory) and [tasks](../tgzr.orgs.modules.tasks)).

Install it in an org project like any module:

```bash
uv run tgzr.orgs.org modules install tgzr.orgs.modules.community
```

It is versioned in lockstep with the rest of tgzr.core (the repository's git
tag, through hatch-vcs).

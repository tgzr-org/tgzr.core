"""Public contracts of the org's built-in modules (api.md "Module contracts").

- :mod:`.user_documents`: documents a member's edge apps keep (D62);
- :mod:`.services`: service principals (V3-D12);
- :mod:`.links`: links between orgs (V3-D25, cross-org.md);
- :mod:`.secrets`: named secret values, granted per secret (V3-D62).

Later milestones add entities, access, environments and links. The org
binds its builtin handlers to these handles, so clients and the org cannot
drift.
"""

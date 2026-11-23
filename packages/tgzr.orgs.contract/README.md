# tgzr.orgs.contract

The light contract of tgzr orgs (V3-D10): importable without the org server.

- `DomainEvent`: the base class of every event type.
- `StoredEvent`: an event read back from the log.
- `upcast()`: bring stored data to the current `class_version`.

Tests: `uv run pytest packages/tgzr.orgs.contract` from the repository root.

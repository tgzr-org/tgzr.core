# tgzr.core

The tgzr platform in one repository: the org server and its modules, the edge
(desktop, agent, clients, NiceApps), native apps, and the shared
libraries and tools. It replaces the 24 V2 repositories (V3-D1).

- **One uv workspace:** one `uv.lock`, one `.venv`, every package editable.
- **One version:** a tag `vX.Y.Z` releases every platform package at that version,
  with exact pins between them (V3-D3). See `tools/release.py`.
- **Standard packaging only:** wheels, PEP 503/691 indexes, `pyproject.toml`, uv.

## Getting started

```sh
git clone https://github.com/tgzr-org/tgzr.core && cd tgzr.core
uv sync --all-packages
uv run pytest -m "not slow"
```

[AGENTS.md](AGENTS.md) lists every command and rule. Each package's README
describes the package.

## Packages

| Package | What |
|---|---|
| [`tgzr.tools.devops`](packages/tgzr.tools.devops) | Agent skills sync and check, hub data |
| [`tgzr.libs.package_management`](packages/tgzr.libs.package_management) | uv subprocesses, indexes, resolution, the hub catalog |
| [`tgzr.libs.plugins`](packages/tgzr.libs.plugins) | plugins discovered through entry points; `packaging` only, runs inside native apps |
| [`tgzr.libs.services`](packages/tgzr.libs.services) | typed services for NiceApps, native apps and scripts; no dependencies |
| [`tgzr.libs.nice`](packages/tgzr.libs.nice) | NiceGUI controls, remote UI, themes, branding |
| [`tgzr.edge.home_manager`](packages/tgzr.edge.home_manager) | The tgzr home folder: layout, atomic files, locks |
| [`tgzr.edge.nice_apps.example`](packages/tgzr.edge.nice_apps.example) and the MOTD examples | Example NiceApps |
| [`tgzr.edge.nice_brandings.example`](packages/tgzr.edge.nice_brandings.example) | Example branding plugin |

These are only a few of them. The `tgzr-overview`
[skill](packages/tgzr.tools.devops/src/tgzr/tools/devops/agent_skills/tgzr-overview/SKILL.md)
lists them all: the event store, the org and its modules, the contracts, the agent, the desktop,
the apps and the native apps.

## License

GPL-3.0, see [LICENSE](LICENSE).

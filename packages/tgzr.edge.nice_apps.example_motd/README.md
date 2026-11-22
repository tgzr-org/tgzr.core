# tgzr.edge.nice_apps.example_motd

Message of the day: the service: an example app for `tgzr.edge.nice_client`.

The three MOTD examples show services between apps (D65, the
`tgzr-nice-app` skill's "Services between apps"):

| Package | Role |
|---|---|
| [tgzr.edge.nice_apps.example_motd](../tgzr.edge.nice_apps.example_motd) | **provides** the service: the contract `MotdService` and its default implementation |
| [tgzr.edge.nice_apps.example_motd_emoji](../tgzr.edge.nice_apps.example_motd_emoji) | **overrides** it: another implementation, emoji-only messages |
| [tgzr.edge.nice_apps.example_motd_widget](../tgzr.edge.nice_apps.example_motd_widget) | **uses** it: a widget showing the message in a dialog |

A service-only app (no page, no widget). It defines the contract and provides
its default implementation, a message picked from a fixed pool:

```python
# service.py
class MotdService(Service):
    @abstractmethod
    def message(self) -> str: ...


class PoolMotd(MotdService):
    def message(self) -> str:
        return random.choice(MESSAGES)


# __init__.py
app.provide(MotdService, PoolMotd, priority=ServicePriority.DEFAULT)
```

`DEFAULT` is the lowest priority: any other implementation installed in the
client replaces this one. Apps using the service add this package to their
`dependencies` (it is released in lockstep with `tgzr.core`, so an incompatible
change of `MotdService` needs a new service name) and import `MotdService` from
`tgzr.edge.nice_apps.example_motd.service`.

## Development

From the root of the `tgzr.core` monorepo, after `uv sync --all-packages`:

```sh
uv run pytest packages/tgzr.edge.nice_apps.example_motd
```

Needs `tgzr.edge.nice_client` with services (client API 2.5, D65). These tests are skipped until `tgzr.edge.nice_client` is ported to `tgzr.core`
(milestone M5): `tests/conftest.py` skips them when it is not installed.

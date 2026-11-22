# tgzr.edge.nice_apps.example_motd_widget

Message of the day: a widget using the service: an example app for `tgzr.edge.nice_client`.

The three MOTD examples show services between apps (D65, the
`tgzr-nice-app` skill's "Services between apps"):

| Package | Role |
|---|---|
| [tgzr.edge.nice_apps.example_motd](../tgzr.edge.nice_apps.example_motd) | **provides** the service: the contract `MotdService` and its default implementation |
| [tgzr.edge.nice_apps.example_motd_emoji](../tgzr.edge.nice_apps.example_motd_emoji) | **overrides** it: another implementation, emoji-only messages |
| [tgzr.edge.nice_apps.example_motd_widget](../tgzr.edge.nice_apps.example_motd_widget) | **uses** it: a widget showing the message in a dialog |

Requires `tgzr.edge.nice_apps.example_motd` for the contract, and uses
whichever implementation the client bound:

```python
motd = app.require(MotdService)  # at module level


@app.widget("motd", title="Message of the day", icon="campaign", size=(1, 1))
def motd_widget() -> None:
    ...  # a tile; on click:
    text.set_text(motd.get().message())  # typed: a MotdService
    dialog.open()
```

Its only feature is the widget `widget:example_motd_widget:motd`: add it to
the home screen and click it. The client refuses this app when no installed
app provides the service (Manage's Plugins page says why), and sets the
provider up before it.

## Development

From the root of the `tgzr.core` monorepo, after `uv sync --all-packages`:

```sh
uv run pytest packages/tgzr.edge.nice_apps.example_motd_widget
```

Needs `tgzr.edge.nice_client` with services (client API 2.5, D65). These tests are skipped until `tgzr.edge.nice_client` is ported to `tgzr.core`
(milestone M5): `tests/conftest.py` skips them when it is not installed.

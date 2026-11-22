# tgzr.edge.nice_apps.example_motd_emoji

Message of the day: an emoji implementation: an example app for `tgzr.edge.nice_client`.

The three MOTD examples show services between apps (D65, the
`tgzr-nice-app` skill's "Services between apps"):

| Package | Role |
|---|---|
| [tgzr.edge.nice_apps.example_motd](../tgzr.edge.nice_apps.example_motd) | **provides** the service: the contract `MotdService` and its default implementation |
| [tgzr.edge.nice_apps.example_motd_emoji](../tgzr.edge.nice_apps.example_motd_emoji) | **overrides** it: another implementation, emoji-only messages |
| [tgzr.edge.nice_apps.example_motd_widget](../tgzr.edge.nice_apps.example_motd_widget) | **uses** it: a widget showing the message in a dialog |

Requires `tgzr.edge.nice_apps.example_motd` and implements its contract with
emoji-only messages:

```python
class EmojiMotd(MotdService):
    def message(self) -> str:
        return random.choice(MESSAGES)  # "☀️ ☕ 💻", "💾 💾 💾"...


app.provide(MotdService, EmojiMotd)  # priority PROD, above the base app's DEFAULT
```

Install it in a client next to the base app: every app using the MOTD service
gets emojis, without any change to them. Manage's Plugins page shows which
implementation is bound. Another app providing the service at `PROD` would be
a conflict: give one of them `BETA` or `DEV` (a higher priority) to choose.

## Development

From the root of the `tgzr.core` monorepo, after `uv sync --all-packages`:

```sh
uv run pytest packages/tgzr.edge.nice_apps.example_motd_emoji
```

Needs `tgzr.edge.nice_client` with services (client API 2.5, D65). These tests are skipped until `tgzr.edge.nice_client` is ported to `tgzr.core`
(milestone M5): `tests/conftest.py` skips them when it is not installed.

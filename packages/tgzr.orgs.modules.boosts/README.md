# tgzr.orgs.modules.boosts

A first-party [tgzr.orgs.org](../tgzr.orgs.org) module: **boosts and trust** (V3-D89), for an org that runs
[points](../tgzr.orgs.modules.points). It has no data of its own: it contributes two kinds of points
and one earning rule.

- **Boosts** are earned by using TGZR and are only good for others: give them to people.
- **Trust** is what the boosts someone received became. They spend it, or keep it; how much they
  hold is public.
- `boosts.daily`: once a day (UTC), the daily boosts times the days in a row. A missed day starts
  the count again.

The amounts are the settings key `boosts.rules` (org admins, on the org root):

| Field | Default | |
|---|---|---|
| `daily` | 10 | boosts for a day, times the days in a row |
| `longest_streak` | 20 | the day after which it no longer grows: 200 a day |
| `welcome` | 100 | added the first time |
| `boosts_per_trust` | 5 | boosts received for 1 trust |

A change applies to what comes next, never to what people have.

The org installs `tgzr.orgs.modules.boosts[org]`.

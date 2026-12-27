# tgzr.edge.nice_apps.points

**Boost & Trust**, an app for [tgzr.edge.nice_client](../tgzr.edge.nice_client): a person's points,
wherever their org keeps them (V3-D89). The
[points_client](../tgzr.orgs.modules.points_client) module deploys it.

- The page shows what the user has, how many days in a row they came, and what came in and went
  out. **Give** gives boosts to a member of the org.
- The day's boosts come by themselves when the client connects, and each half hour it checks for a
  new day. A notification says so (a switch on the page turns it off).
- A widget, `widget:points:balance`, shows the balances.

When the org has no points org, or it does not answer, the page says so and what to do.

## Charging points from another app

Depend on this package and require its service:

```python no-check
from tgzr.edge.nice_apps.points.service import PointsService

points = app.require(PointsService)

paid = await points.get().pay(
    "trust",
    app="shop",
    what="Buy a hat",
    minimum=10,
    prepare=start_sale,  # blocking: amount -> the id of what is bought, kept by your module
    cancel=cancel_sale,  # blocking: the payment was refused
)
if paid is not None and paid.receipt is not None:
    ...  # send paid.receipt to your module, which checks it
```

The person always agrees in this app's own dialog, which chooses the amount. If the connection
drops half way, trying again does not pay twice, and `receipt(reference)` gives the receipt of a
past payment: look for unfinished ones when your app connects. The service also has `status()`,
`give(member)` and `scores(members)`.

# tgzr.edge.nice_apps.points

**Boost & Trust**, an app for [tgzr.edge.nice_client](../tgzr.edge.nice_client): a person's points,
wherever their org keeps them (V3-D89). The
[points_client](../tgzr.orgs.modules.points_client) module deploys it.

- The page shows what the user has, the boosts received on the way to their next trust, the day's
  boosts times their streak bonus, and week by week what came in and went out: from whom, to whom,
  and for what. **Boost someone** gives boosts to a member of the org.
- **Boost** on a message of [Talky](../tgzr.edge.nice_apps.talky) opens the same dialog for its author.
- The day's boosts come by themselves right after signing in, and each half hour it checks for a
  new day. A notification says so.
- Two widgets celebrate when something goes up, and open the details on a click:
  `widget:points:balance` has a gauge each for the streak, the boosts and the trust, and
  `widget:points:ring` has one for all three, placed as in the TGZR logo, with the streak in
  the middle.
- The ring is also in the header, on every page. It celebrates each sign-in, once the points are
  read, then reads them every 5 minutes. **Preferences** turns it off, and the notification of the
  day's boosts too.
- The streak is magenta, boosts are yellow and trust is cyan: the three lights of the TGZR logo, at 70% opacity. An
  app that shows them takes the colors from `tgzr.edge.nice_apps.points.colors` (`ink` for text and
  icons, `color` for fills, `fill(button, TRUST)`).

When the org has no points org, or it does not answer, the page says so and what to do. The desktop signs
the user in to the points org right after their own org. When it could not, or the org chose its points org
since, the page has a **Connect** button. It has one too when somebody else is signed in to the points org
on this desktop: a person only ever sees and spends their own points.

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

In the history, a payment says only the app it was made in, unless that app explains its own:
`points.get().explain("shop", fn)` in an `@app.startup` handler, where `fn` (blocking) gets the
references and returns a `Spending(title, url)` for those it knows.

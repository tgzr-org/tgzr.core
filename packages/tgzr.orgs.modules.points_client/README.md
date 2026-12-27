# tgzr.orgs.modules.points_client

A first-party [tgzr.orgs.org](../tgzr.orgs.org) module for an org whose apps use points (V3-D89): it
says **which org keeps the points**, and checks the receipts that org signs. Its app,
`tgzr.edge.nice_apps.points`, is deployed to every member.

## Choosing the points org

1. Link this org to one that runs [points](../tgzr.orgs.modules.points) (admin UI, Links), asking for the
   service connection `points_client`. Skip this when this org runs `points` itself.
2. In the Settings app, on the org root, choose it in **Points org** (`points_client.points_org`).

There is one points org per org, chosen explicitly. `points_client.status` tells whether it can be
used, and says what to do when it cannot.

## Being paid in points

A module requires `points_client`, prepares what is bought (an aggregate with an id), and counts
it once it has the receipt for that id:

```python no-check
from tgzr.orgs.modules.points_client.server import check_receipt

receipt = check_receipt(ctx, payload.receipt)  # signed by this org's points org, for the caller
if (receipt.app, receipt.reference, receipt.kind, receipt.amount) != ("shop", sale_id, "trust", price):
    raise CommandRejected("this receipt is for something else")
```

`check_receipt` checks who signed it, for which org, and who paid. The app, the reference, the
kind and the amount are the module's to check. The desktop side is the `PointsService` of
[tgzr.edge.nice_apps.points](../tgzr.edge.nice_apps.points).

The org installs `tgzr.orgs.modules.points_client[org]`.

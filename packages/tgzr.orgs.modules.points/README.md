# tgzr.orgs.modules.points

A first-party [tgzr.orgs.org](../tgzr.orgs.org) module: **a wallet per person** (V3-D89). The org
that runs it is a **points org**: its own members use it, and so do the members of the orgs
linked to it, through [points_client](../tgzr.orgs.modules.points_client).

- A wallet belongs to a person as every org names them: `<issuer>|<subject>`. A person gives and
  spends their own points only.
- The module knows no kind of points and no way to earn them. Other modules contribute them:
  `points.kinds` (`PointKind`) and `points.rules` (`EarningRule`). The first-party ones are in
  [boosts](../tgzr.orgs.modules.boosts); a points org may have others. A kind says its own words
  (`verb="Boost"`, `past="Boosted"`), and a rule may show how an amount is made (`bonus`: a base,
  times a streak).
- **Giving** takes the points at once; they reach the other wallet a moment later, exactly once.
  A kind may become another one when it is given (`gives`, `per`); what is too little for one
  waits for the next gift.
- **Spending** names the org that is paid, the app and a reference, and is done once per
  reference. The **receipt** is a token this org signs for that org. It does not expire and can
  be asked for again.
- `points.scores` tells anyone how many of the **public** kinds people have.
- `points.Wallet.grant` gives points to anyone: org admins, and holders of `org:self#points:issuer`
  (people, services or linked orgs). There is no limit on what an issuer grants.

```python
from tgzr.orgs.modules.points import contract as points

session.command(points.spend, {"kind": "trust", "amount": 10, "org": shop_url, "app": "wishes", "reference": vote_id})
token = session.query(points.receipt, {"org": shop_url, "reference": vote_id}).token
```

## Running a points org

1. Install `tgzr.orgs.modules.points[org]` and `tgzr.orgs.modules.boosts[org]`. The org needs its
   public URL (`PUBLIC_URL`): receipts are signed in its name.
2. Open membership (admin UI, Members), so that people of the linked orgs have a wallet without an
   invitation. Members of an org can see each other's names.
3. Links: accept the orgs that ask for the service connection `points_client`, or let the policy
   accept them.

Every org concerned must use the same identity provider.

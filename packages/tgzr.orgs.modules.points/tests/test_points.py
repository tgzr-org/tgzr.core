"""The points module, with the boosts module's kinds and rules (V3-D89)."""

from __future__ import annotations

import subprocess
import sys
from datetime import UTC, datetime, timedelta

import pytest
import tgzr.orgs.modules.boosts.server as boosts_server
import tgzr.orgs.modules.points.server as points_server
from org_conftest import *  # noqa: F403 - the org fixtures (org, issuer...)
from org_conftest import ISSUER, add_service, make_org_settings, member_token, service_token
from tgzr.orgs.modules.boosts.contract import BoostRules, rules_key
from tgzr.orgs.modules.boosts.server import daily_bonus, earn_daily
from tgzr.orgs.org.auth import Forbidden, system_principal
from tgzr.orgs.org.modules import CommandRejected

A = system_principal("test")
SHOP = "https://shop.test"


@pytest.fixture
def org_settings(config, tmp_path):
    return make_org_settings(config, tmp_path, public_url="https://points.test")


@pytest.fixture
def first_party_modules():
    return [boosts_server.module, points_server.module]


class Person:
    def __init__(self, org, issuer, sub: str) -> None:
        self.org = org
        self.token = member_token(org, issuer, sub, "member")
        self.principal = org.authenticator.authenticate(self.token)
        self.actor = f"{ISSUER}|{sub}"

    def do(self, command: str, **payload):
        res = self.org.commands.execute(self.principal, "points.Wallet", command, payload)
        self.org.catch_up()
        return res

    def q(self, name: str, **params):
        return self.org.queries.run(self.principal, "points", name, params)

    def has(self, kind: str) -> int:
        return self.q("wallet").balances[kind].amount


@pytest.fixture
def people(org, issuer):
    org.seed_access()
    found = [Person(org, issuer, n) for n in ("ada", "ben", "cy")]
    org.catch_up()
    return found


def give_boosts(org, person, amount: int) -> None:
    org.commands.execute(A, "points.Wallet", "grant", {"kind": "boost", "amount": amount, "to": person.actor})
    org.catch_up()


def test_a_day_of_use_gives_boosts_once(people):
    ada, *_ = people
    [rule] = ada.q("wallet").rules
    assert (rule.name, rule.available) == ("boosts.daily", 110)  # 10, and 100 to start with
    ada.do("claim", rule="boosts.daily")
    assert ada.has("boost") == 110
    [rule] = ada.q("wallet").rules
    assert rule.available == 0 and rule.state["streak"] == 1
    assert (rule.base, rule.times, rule.times_title) == (10, 1, "streak bonus")
    with pytest.raises(CommandRejected) as e:
        ada.do("claim", rule="boosts.daily")
    assert e.value.reason == "nothing_to_earn"
    with pytest.raises(CommandRejected, match="no earning rule"):
        ada.do("claim", rule="boosts.hourly")


def test_the_streak(org):
    ctx = org.commands.module_context("points")
    day = datetime(2027, 1, 1, 23, 59, tzinfo=UTC)
    state, got = {}, []
    for i in range(22):
        earned = earn_daily(ctx, state, day + timedelta(days=i))
        got.append(earned.amount)
        state = earned.state
    assert got[:3] == [110, 20, 30] and got[19:] == [200, 200, 200]  # up to 20 days
    assert earn_daily(ctx, state, day + timedelta(days=21, seconds=30)) is None  # the same day
    assert daily_bonus(ctx, state, day + timedelta(days=21)).times == 20  # no more than what counts
    assert daily_bonus(ctx, {"day": "2027-01-01", "streak": 2}, day + timedelta(days=1)).times == 3  # not claimed yet
    assert daily_bonus(ctx, {"day": "2027-01-01", "streak": 2}, day + timedelta(days=2)).times == 1  # a day missed
    assert earn_daily(ctx, state, day + timedelta(days=5)) is None  # a clock that went back
    back = earn_daily(ctx, state, day + timedelta(days=23))  # a day missed
    assert back.amount == 10 and back.state["streak"] == 1


def test_boosts_become_the_receivers_trust(org, people):
    ada, ben, cy = people
    give_boosts(org, ada, 100)
    ada.do("give", kind="boost", amount=12, to=ben.actor)
    assert ada.has("boost") == 88 and ada.has("trust") == 0
    mine = ben.q("wallet").balances["trust"], ben.q("wallet").balances["boost"]
    assert (mine[0].amount, mine[1].amount, mine[1].rest) == (2, 0, 2)
    ada.do("give", kind="boost", amount=3, to=ben.actor)  # with the 2 that waited: one more
    assert ben.has("trust") == 3 and ben.q("wallet").balances["boost"].rest == 0
    moves = ben.q("history").moves
    assert [(m.what, m.kind, m.amount, m.other) for m in moves] == [
        ("received", "trust", 1, ada.actor),
        ("received", "trust", 2, ada.actor),
    ]
    assert moves[0].other_name and [m.given for m in moves] == [3, 12]
    assert {k.name: (k.verb, k.past) for k in ben.q("kinds")} == {
        "boost": ("Boost", "Boosted"),
        "trust": ("Trust", "Trusted"),
    }
    assert [(m.what, m.amount) for m in ada.q("history").moves] == [("gave", -3), ("gave", -12), ("granted", 100)]
    assert cy.q("history").moves == []


def test_gifts_refused(org, people):
    ada, ben, _ = people
    give_boosts(org, ada, 10)
    org.commands.execute(A, "points.Wallet", "grant", {"kind": "trust", "amount": 5, "to": ada.actor})
    for payload, why in (
        ({"kind": "boost", "amount": 5, "to": ada.actor}, "yourself"),
        ({"kind": "boost", "amount": 11, "to": ben.actor}, "you have 10"),
        ({"kind": "trust", "amount": 1, "to": ben.actor}, "cannot be given"),
        ({"kind": "gold", "amount": 1, "to": ben.actor}, "no 'gold' points"),
        ({"kind": "boost", "amount": 1, "to": "https://elsewhere|ben"}, "elsewhere"),
    ):
        with pytest.raises(CommandRejected, match=why):
            ada.do("give", **payload)
    assert ada.has("boost") == 10


def test_a_rule_change_keeps_what_people_have(org, people):
    ada, ben, _ = people
    give_boosts(org, ada, 100)
    ada.do("give", kind="boost", amount=10, to=ben.actor)
    org.commands.execute(
        A, "settings.Value", "set", {"entity_id": None, "key": rules_key.name, "values": {"boosts_per_trust": 10}}
    )
    org.catch_up()
    ada.do("give", kind="boost", amount=10, to=ben.actor)
    assert ben.has("trust") == 2 + 1
    assert [k.per for k in ada.q("kinds") if k.name == "boost"] == [10]
    assert BoostRules().boosts_per_trust == 5


def test_spending_is_paid_once_and_receipted(org, people):
    ada, ben, _ = people
    org.commands.execute(A, "points.Wallet", "grant", {"kind": "trust", "amount": 25, "to": ada.actor})
    pay = {"kind": "trust", "amount": 20, "org": SHOP + "/", "app": "wishes", "reference": "vote-1"}
    assert ada.q("receipt", org=SHOP, reference="vote-1").token is None
    ada.do("spend", **pay)
    ada.do("spend", **pay)  # again: already paid
    assert ada.has("trust") == 5
    with pytest.raises(CommandRejected, match="already paid"):
        ada.do("spend", **{**pay, "amount": 5})
    with pytest.raises(CommandRejected) as e:
        ada.do("spend", **{**pay, "reference": "vote-2"})
    assert e.value.reason == "not_enough_points"
    assert ada.q("receipt", org=SHOP, reference="vote-1").token
    assert ben.q("receipt", org=SHOP, reference="vote-1").token is None  # one's own only
    assert ada.q("wallet").balances["trust"].earned == 25
    move = ada.q("history").moves[0]
    assert (move.what, move.org, move.app, move.reference) == ("spent", SHOP, "wishes", "vote-1")


def test_scores_are_public_kinds_only(org, people):
    ada, ben, _ = people
    give_boosts(org, ada, 50)
    ada.do("give", kind="boost", amount=7, to=ben.actor)
    found = ada.q("scores", people=[ben.actor, f"{ISSUER}|nobody"])
    assert list(found[ben.actor]) == ["trust"]
    assert (found[ben.actor]["trust"].amount, found[ben.actor]["trust"].rest) == (1, 0)
    assert found[f"{ISSUER}|nobody"]["trust"].amount == 0


def test_who_may_grant(org, people):
    ada, *_ = people
    with pytest.raises(Forbidden):
        ada.do("grant", kind="boost", amount=5, to=ada.actor)
    with pytest.raises(Forbidden):  # the module's own
        ada.do("receive", owner=ada.actor, sender="x", kind="boost", amount=5)
    sid = add_service(org, "perks", "points:issuer")
    org.catch_up()
    service = org.authenticator.authenticate(service_token(org, sid))
    org.commands.execute(
        service, "points.Wallet", "grant", {"kind": "boost", "amount": 5, "to": ada.actor, "reason": "A task done"}
    )
    org.catch_up()
    assert ada.has("boost") == 5
    assert [(m.what, m.reason) for m in ada.q("history").moves] == [("granted", "A task done")]


def test_history_pages(org, people):
    ada, *_ = people
    for n in range(1, 6):
        give_boosts(org, ada, n)
    first = ada.q("history", limit=2)
    second = ada.q("history", limit=2, before=first.next)
    last = ada.q("history", limit=2, before=second.next)
    assert [[m.amount for m in p.moves] for p in (first, second, last)] == [[5, 4], [3, 2], [1]]
    assert last.next is None


def test_history_by_period(org, people):
    ada, *_ = people
    before = datetime.now(UTC)
    give_boosts(org, ada, 1), give_boosts(org, ada, 2)
    [second, first] = ada.q("history").moves
    assert first.at.tzinfo is not None and before <= first.at <= second.at
    page = ada.q("history", since=second.at)
    assert [m.amount for m in page.moves] == [2] and page.older == first.at
    page = ada.q("history", since=before, until=second.at)
    assert [m.amount for m in page.moves] == [1] and page.older is None
    assert ada.q("history", since=datetime.now(UTC) + timedelta(days=1)).older == second.at


@pytest.mark.parametrize("name", ["points", "boosts"])
def test_contracts_import_without_the_org(name):
    code = f"import sys, tgzr.orgs.modules.{name}.contract; assert 'tgzr.orgs.org' not in sys.modules"
    subprocess.run([sys.executable, "-c", code], check=True)

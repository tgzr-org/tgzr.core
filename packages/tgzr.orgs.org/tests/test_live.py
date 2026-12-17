"""The live channel (V3-D77): ``/live/stream``, ``/live/publish``, ``/live/presence``."""

from __future__ import annotations

import asyncio
import json
import threading
import time

import httpx
import pytest
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.tasks.server
from org_conftest import ISSUER, add_member, bearer
from tgzr.orgs.org.live import PRESENCE_TOPIC, LiveHub
from tgzr.orgs.org.modules import LiveTopic, Module, ModuleDefinitionError

livetest = Module(
    namespace="livetest",
    version="1.0.0",
    publisher="platform",
    permissions={"livetest:read": {"entity": "viewer"}, "livetest:write": {"entity": "contributor"}},
    live_topics={
        "typing": LiveTopic(read="livetest:read", publish="livetest:write"),
        "notice": LiveTopic(read="livetest:read"),
    },
)


@pytest.fixture
def first_party_modules():
    return [tgzr.orgs.modules.directory.server.module, tgzr.orgs.modules.tasks.server.module, livetest]


def read_live(url, headers, topics, until, timeout=8.0):
    """Read live frames in a thread until ``until(messages)``; returns (status, messages, specials)."""
    out: dict = {"status": None, "msgs": [], "specials": [], "open": threading.Event()}

    def run():
        try:
            with httpx.stream(
                "GET", f"{url}/live/stream", headers=headers, params={"topic": topics}, timeout=timeout
            ) as r:
                out["status"] = r.status_code
                out["open"].set()
                if r.status_code != 200:
                    return
                event, data = None, []
                for line in r.iter_lines():
                    if line.startswith("event: "):
                        event = line[7:]
                    elif line.startswith("data: "):
                        data.append(line[6:])
                    elif line == "":
                        if event and event.startswith("tgzr."):
                            out["specials"].append(event)
                        elif event:
                            out["msgs"].append(json.loads("\n".join(data)))
                        event, data = None, []
                        if until(out["msgs"]):
                            return
        except httpx.HTTPError:
            pass
        finally:
            out["open"].set()

    th = threading.Thread(target=run, daemon=True)
    th.start()
    out["open"].wait(timeout)
    out["thread"] = th
    return out


def test_module_rejects_a_bad_live_topic():
    with pytest.raises(ModuleDefinitionError, match="live topic"):
        Module(namespace="bad", version="1.0.0", publisher="t", live_topics={"Typing!": LiveTopic(read="x")})
    with pytest.raises(ModuleDefinitionError, match="needs a LiveTopic"):
        Module(namespace="bad", version="1.0.0", publisher="t", live_topics={"typing": "x"})  # type: ignore[dict-item]


def test_registry_names_topics_by_namespace(org):
    assert set(org.registry.live_topics) >= {"livetest.typing", "livetest.notice"}


def test_publish_reaches_subscribers_of_that_object_only(live_org, issuer):
    tok = bearer(issuer.token())
    got = read_live(live_org, tok, ["livetest.typing@entity:1"], until=lambda m: len(m) >= 1)
    time.sleep(0.3)
    for obj in ("entity:2", "entity:1"):
        r = httpx.post(
            f"{live_org}/live/publish",
            headers=tok,
            json={"topic": "livetest.typing", "object": obj, "data": {"typing": True}},
        )
        assert r.status_code == 202, r.text
    got["thread"].join(8)
    assert got["status"] == 200
    assert [(m["topic"], m["object"], m["data"]) for m in got["msgs"]] == [
        ("livetest.typing", "entity:1", {"typing": True})
    ]
    assert got["msgs"][0]["sender"]  # the member id


def test_unknown_topic_and_bad_key_are_refused(live_org, issuer):
    tok = bearer(issuer.token())
    r = httpx.get(f"{live_org}/live/stream", headers=tok, params={"topic": "nope.typing@entity:1"})
    assert r.status_code == 422 and "unknown live topic" in r.text
    r = httpx.get(f"{live_org}/live/stream", headers=tok, params={"topic": "livetest.typing"})
    assert r.status_code == 422 and "<topic>@<object>" in r.text


def test_publish_refuses_org_only_topics_and_large_data(live_org, issuer):
    tok = bearer(issuer.token())
    r = httpx.post(f"{live_org}/live/publish", headers=tok, json={"topic": "livetest.notice", "object": "entity:1"})
    assert r.status_code == 422 and "does not take publishes" in r.text
    r = httpx.post(
        f"{live_org}/live/publish",
        headers=tok,
        json={"topic": "livetest.typing", "object": "entity:1", "data": {"x": "y" * 5000}},
    )
    assert r.status_code == 422 and "4096" in r.text


def test_permissions_are_checked_on_the_object(live_org, org, issuer):
    add_member(org, "bob")  # no role, no relation
    tok = bearer(issuer.token("bob"))
    r = httpx.get(f"{live_org}/live/stream", headers=tok, params={"topic": "livetest.typing@entity:1"})
    assert r.status_code == 403
    r = httpx.post(f"{live_org}/live/publish", headers=tok, json={"topic": "livetest.typing", "object": "entity:1"})
    assert r.status_code == 403


def test_the_refusal_names_the_refused_topics(live_org, org, issuer):
    """Clients drop the topics named in ``object`` and follow the others (V3-D77)."""
    add_member(org, "bob")
    tok = bearer(issuer.token("bob"))
    topics = [f"{PRESENCE_TOPIC}@org:self", "livetest.typing@entity:1", "livetest.notice@entity:2"]
    r = httpx.get(f"{live_org}/live/stream", headers=tok, params=[("topic", t) for t in topics])
    assert r.status_code == 403
    problem = r.json()
    assert problem["type"].endswith("/permission_denied")
    assert problem["object"] == "livetest.notice@entity:2, livetest.typing@entity:1"


def test_presence_online_while_streaming(live_org, org, issuer):
    tok = bearer(issuer.token())
    alice = org.member_book.by_identity(ISSUER, "alice").id
    assert httpx.get(f"{live_org}/live/presence", headers=tok).json() == {"members": {}}
    got = read_live(live_org, tok, [f"{PRESENCE_TOPIC}@org:self"], until=lambda m: len(m) >= 1)
    got["thread"].join(8)
    assert got["msgs"][0]["sender"] == alice and got["msgs"][0]["data"] == {
        "state": "online",
        "mode": "online",
        "until": None,
    }
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and httpx.get(f"{live_org}/live/presence", headers=tok).json()["members"]:
        time.sleep(0.1)  # the stream closed: alice goes offline
    assert httpx.get(f"{live_org}/live/presence", headers=tok).json() == {"members": {}}


def test_presence_modes_over_http(live_org, org, issuer):
    tok = bearer(issuer.token())
    alice = org.member_book.by_identity(ISSUER, "alice").id
    soon = time.time() + 3600
    got = read_live(
        live_org,
        tok,
        [f"{PRESENCE_TOPIC}@org:self"],
        until=lambda m: [x["data"].get("mode") for x in m][-2:] == ["focused", "online"],
    )
    got["open"].wait(5)
    deadline = time.monotonic() + 5
    while (
        time.monotonic() < deadline
        and alice not in httpx.get(f"{live_org}/live/presence", headers=tok).json()["members"]
    ):
        time.sleep(0.05)
    r = httpx.post(f"{live_org}/live/presence", headers=tok, json={"mode": "focused", "until": soon})
    assert r.status_code == 202
    assert httpx.get(f"{live_org}/live/presence", headers=tok).json() == {"members": {alice: "focused"}}
    assert httpx.post(f"{live_org}/live/presence", headers=tok, json={"mode": "online"}).status_code == 202
    got["thread"].join(8)
    assert got["msgs"][-2]["data"] == {"state": "focused", "mode": "focused", "until": soon}
    # focused and hidden need an end within a day
    for body in ({"mode": "hidden"}, {"mode": "hidden", "until": time.time() + 2 * 86400}, {"mode": "away"}):
        assert httpx.post(f"{live_org}/live/presence", headers=tok, json=body).status_code in (400, 422)


def test_presence_topic_is_for_members_on_org_self(live_org, issuer):
    tok = bearer(issuer.token())
    r = httpx.get(f"{live_org}/live/stream", headers=tok, params={"topic": f"{PRESENCE_TOPIC}@entity:1"})
    assert r.status_code == 403


# -- the hub alone ---------------------------------------------------------------


def test_hub_presence_heartbeat_and_expiry():
    now = [1000.0]
    hub = LiveHub("t:public", clock=lambda: now[0])

    async def scenario():
        loop = asyncio.get_running_loop()
        watcher = hub.subscribe(frozenset({(PRESENCE_TOPIC, "org:self")}), None, loop)
        a = hub.subscribe(frozenset(), "m1", loop)
        b = hub.subscribe(frozenset(), "m1", loop)  # a second stream of the same member
        assert hub.online() == ["m1"]
        hub.unsubscribe(a)
        assert hub.online() == ["m1"]  # still one stream open
        hub.unsubscribe(b)
        await asyncio.sleep(0)
        states = []
        while not watcher.queue.empty():
            states.append(watcher.queue.get_nowait()["data"]["state"])
        assert states == ["online", "offline"]
        assert hub.online() == []
        # a heartbeat heard from another process counts until OFFLINE_AFTER
        hub._deliver({"topic": PRESENCE_TOPIC, "object": "org:self", "sender": "m2", "data": {}, "ts": now[0]})
        assert hub.online() == ["m2"]
        now[0] += 80
        assert hub.online() == []

    asyncio.run(scenario())


def test_hub_presence_modes():
    now = [1000.0]
    hub = LiveHub("t:public", clock=lambda: now[0])

    async def scenario():
        loop = asyncio.get_running_loop()
        watcher = hub.subscribe(frozenset({(PRESENCE_TOPIC, "org:self")}), None, loop)
        a = hub.subscribe(frozenset(), "m1", loop)
        hub.subscribe(frozenset(), "m2", loop)
        hub.set_mode("m1", "focused", now[0] + 3600)
        hub.set_mode("m2", "hidden", now[0] + 60)
        assert hub.presence() == {"m1": "focused"}  # m2 is hidden: seen offline
        assert hub.online() == ["m1"]
        await asyncio.sleep(0)
        sent = []
        while not watcher.queue.empty():
            msg = watcher.queue.get_nowait()
            sent.append((msg["sender"], msg["data"]["state"]))
        assert sent[-2:] == [("m1", "focused"), ("m2", "offline")]
        hub.beat()  # no heartbeat for a hidden member
        await asyncio.sleep(0)
        beats = []
        while not watcher.queue.empty():
            beats.append(watcher.queue.get_nowait()["sender"])
        assert beats == ["m1"]
        now[0] += 61  # m2's hidden time is over: online again
        assert hub.presence() == {"m1": "focused", "m2": "online"}
        # another process learns the mode from the signal
        other = LiveHub("t:public", clock=lambda: now[0])
        other._deliver(
            {
                "topic": PRESENCE_TOPIC,
                "object": "org:self",
                "sender": "m1",
                "data": {"state": "focused", "mode": "focused", "until": now[0] + 100},
                "ts": now[0],
            }
        )
        assert other.presence() == {"m1": "focused"}
        # a hidden member's new stream says nothing
        hub.unsubscribe(a)
        hub.set_mode("m1", "hidden", now[0] + 100)
        await asyncio.sleep(0)
        while not watcher.queue.empty():
            watcher.queue.get_nowait()
        hub.subscribe(frozenset(), "m1", loop)
        await asyncio.sleep(0)
        assert watcher.queue.empty()
        with pytest.raises(ValueError):
            hub.set_mode("m1", "away")

    asyncio.run(scenario())


def test_hub_drops_oldest_when_a_subscriber_lags():
    hub = LiveHub("t:public")

    async def scenario():
        sub = hub.subscribe(frozenset({("x.y", "o")}), None, asyncio.get_running_loop())
        for i in range(300):
            hub.publish("x.y", "o", {"i": i}, sender=None)
        await asyncio.sleep(0.01)
        items = []
        while not sub.queue.empty():
            items.append(sub.queue.get_nowait()["data"]["i"])
        assert len(items) == 256 and items[-1] == 299

    asyncio.run(scenario())


# -- through tgzr.orgs.connect ------------------------------------------------------


def test_connect_session_live_stream_publish_presence(live_org, org, issuer):
    from tgzr.orgs.connect import OrgSession, StaticToken

    session = OrgSession(live_org, StaticToken(issuer.token()))
    stream = session.live_stream([("livetest.typing", "entity:7"), (PRESENCE_TOPIC, "org:self")])
    got: list[dict] = []

    def read():
        for signal in stream:
            got.append(signal)
            if any(s["topic"] == "livetest.typing" for s in got):
                return

    th = threading.Thread(target=read, daemon=True)
    th.start()
    deadline = time.monotonic() + 5
    while not stream.connected and time.monotonic() < deadline:
        time.sleep(0.05)
    assert session.live_presence()  # our own stream makes us online
    session.live_publish("livetest.typing", "entity:7", {"typing": True})
    th.join(5)
    stream.close()
    assert [s["data"] for s in got if s["topic"] == "livetest.typing"] == [{"typing": True}]

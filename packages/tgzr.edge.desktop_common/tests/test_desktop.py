"""What every desktop window does (tgzr.edge.desktop_common.desktop), with a fake window and agent."""

from __future__ import annotations

import pytest
from desktop_fakes import A, B, make_desktop
from tgzr.edge.agent import AgentError
from tgzr.edge.desktop_common.cli import last_org
from tgzr.edge.desktop_common.deeplink import parse_link
from tgzr.edge.desktop_common.desktop import MAIN
from tgzr.edge.home_manager import Home, OrgInfo

LAUNCH = "http://127.0.0.1:9/?launch=L"


def refused(code, detail=""):
    return AgentError(code, 502, {"error": code, "code": code, "detail": detail})


@pytest.fixture
def desktop(tmp_path):
    d = make_desktop(tmp_path / "home")
    d.start()
    return d


def test_it_opens_the_first_org_then_the_last_one_used(desktop, tmp_path):
    assert desktop.rail == [A, B] and desktop.client.started == [A]
    assert desktop.display.did("load") == [("load", MAIN, A, LAUNCH)]
    assert desktop.client.shown == [(A, True)]
    desktop.select(B)
    assert desktop.client.shown[1:] in ([(A, False), (B, True)], [(B, True), (A, False)])
    assert last_org(tmp_path / "home") == B
    again = make_desktop(tmp_path / "home")
    again.start()
    assert again.client.started == [B]


def test_going_back_to_a_running_org_does_not_start_it_again(desktop):
    rows = [{"org": o, "state": "running", "origin": "http://127.0.0.1:9"} for o in (A, B)]
    desktop.on_event("clients", {"clients": rows})
    desktop.select(B)
    desktop.select(A)
    assert desktop.client.started == [A, B]
    desktop.select(A, "/tasks/mine")  # a link goes to its page
    assert desktop.display.did("load")[-1] == ("load", MAIN, A, "http://127.0.0.1:9/tasks/mine")


def test_without_an_org_it_opens_manage(tmp_path):
    d = make_desktop(tmp_path / "home", orgs=())
    d.start()
    assert d.showing_manage and d.manage.tab == "connections" and d.client.started == []


def test_a_directory_error_is_said_over_add_an_org(tmp_path):
    d = make_desktop(tmp_path / "home", orgs=())
    d.start("the org directory answered HTTP 503")
    assert d.showing_manage and "HTTP 503" in d.display.told[0] and "Add an org" in d.display.told[0]


def test_the_rail_shows_states_and_badges(desktop):
    desktop.on_event(
        "clients", {"clients": [{"org": A, "state": "running", "badge": 4}, {"org": B, "state": "failed"}]}
    )
    a, b = desktop.rail_items()
    assert (a.name, a.suffix, a.selected) == ("Alpha", "● 4", True) and (b.suffix, b.selected) == ("!", False)
    desktop.show_manage()
    assert not any(i.selected for i in desktop.rail_items())


def test_a_stopped_client_offers_to_restart_where_it_was(desktop):
    desktop.select(A, "/apps/notes")
    desktop.on_event("clients", {"clients": [{"org": A, "state": "crashed", "message": "boom"}]})
    view = desktop.view(A)
    assert not view.loaded and view.status == "Alpha stopped: boom" and view.button == "Restart"
    desktop.restart(MAIN, A)
    assert desktop.display.did("load")[-1][3] == "http://127.0.0.1:9/apps/notes?launch=L"


def test_a_client_restarting_itself_is_loaded_again_at_its_new_address(desktop):
    desktop.pop_out(A)
    row = {"org": A, "state": "starting", "message": "restarting"}
    desktop.on_event("clients", {"clients": [row]})
    assert desktop.view(A).status == "Restarting Alpha…" and not desktop.view(A).button
    desktop.on_event("clients", {"clients": [{"org": A, "state": "running", "origin": "http://127.0.0.1:10"}]})
    loads = desktop.display.did("load")[-2:]
    assert {d[1] for d in loads} == {MAIN, "popout-1"} and {d[3] for d in loads} == {"http://127.0.0.1:10/?launch=M"}
    assert desktop.view(A).origin == "http://127.0.0.1:10" and desktop.view(A).loaded


def test_an_org_never_opened_here_signs_in_then_opens(desktop):
    desktop.client.refuse[B] = refused("not_signed_in")
    desktop.select(B, "/apps/notes")
    assert desktop.client.signed_in == [B] and desktop.view(B).loaded
    assert desktop.display.did("load")[-1][3] == "http://127.0.0.1:9/apps/notes?launch=L"


def test_a_sign_in_waits_and_can_be_asked_again(desktop):
    desktop.client.refuse[B] = refused("not_signed_in")
    work = []
    desktop.background = lambda fn, cb: work.append((fn, cb))

    def run(i, error=None):
        fn, callback = work[i]
        if error is not None:
            callback(None, error)
            return
        try:
            result = fn()
        except Exception as e:  # noqa: BLE001
            callback(None, e)
        else:
            callback(result, None)

    def last():
        return len(work) - 1

    desktop.select(B)
    view = desktop.view(B)
    run([i for i, (fn, _) in enumerate(work) if "start_in" in fn.__qualname__][-1])
    first = last()
    assert view.signing_in and "Sign in to Beta in your browser" in view.status
    assert view.button == "Open the browser again"
    before = len(work)
    desktop.select(B)  # its rail button again: the browser is not opened a second time
    assert not [fn for fn, _ in work[before:] if "start_in" in fn.__qualname__]
    desktop.restart(MAIN, B)
    run(last())
    second = last()
    run(first, AgentError("cancelled by a newer sign-in", 409))  # the older one ends: ignored
    assert view.signing_in and "Sign in to Beta" in view.status
    desktop.client.refuse[B] = refused("membership_required", "bob@x.example is not a member")
    work[second][1](None, None)  # signed in
    run(last())
    assert "need an invitation to open Beta" in view.status and "bob@x.example is not a member" in view.status
    assert view.button == "Try again"


def test_signed_in_yet_refused_is_said_not_asked_in_a_loop(desktop):
    desktop.client.refuse[B] = refused("not_signed_in")
    desktop.client.sign_in = lambda org: desktop.client.signed_in.append(org)
    desktop.select(B)
    assert desktop.client.signed_in == [B]
    assert "could not start" in desktop.view(B).status and desktop.view(B).button == "Restart"


def test_a_failed_sign_in_can_be_tried_again(desktop):
    desktop.client.refuse[B] = refused("not_signed_in")

    def sign_in(org):
        raise AgentError("the browser never came back", 400)

    desktop.client.sign_in = sign_in
    desktop.select(B)
    assert "never came back" in desktop.view(B).status and desktop.view(B).button == "Sign in"


def test_a_removed_org_is_not_touched_by_an_older_answer(desktop):
    desktop.background.held = True
    desktop.select(B)
    desktop.remove_rail(B)
    desktop.background.go()
    assert not [d for d in desktop.display.did("load") if d[2] == B]
    assert desktop.rail == [A] and desktop.showing_manage and desktop.current is None


def test_a_page_the_window_cannot_make_says_so(desktop):
    desktop.load_failed(MAIN, A, "no web view")
    assert "could not be shown" in desktop.view(A).status and desktop.view(A).button == "Restart"


def test_links(desktop):
    desktop.open_link("tgzr://b.example/context/e1")
    assert desktop.current == B and desktop.display.did("show") == [("show", MAIN)]
    assert desktop.display.did("load")[-1][3] == "http://127.0.0.1:9/_tgzr/context/e1?launch=L"
    desktop.open_link("")  # a second `tgzr`: only shows the window
    assert len(desktop.display.did("show")) == 2 and desktop.display.messages == []
    desktop.open_link("tgzr://a.example/context")
    assert "expected tgzr://" in desktop.display.messages[0] and desktop.current == B
    desktop.home.add_org("http://dev.local:8000")  # its scheme is kept
    desktop.open_link("tgzr://dev.local:8000")
    assert desktop.current == "http://dev.local:8000"


def test_a_new_window_link_pops_the_org_out(desktop):
    desktop.open_link("tgzr://b.example/tasks/mine?window=new")
    assert desktop.current == A and desktop.display.did("open_window") == [("open_window", "popout-1", "TGZR — Beta")]
    assert desktop.display.did("load")[-1] == ("load", "popout-1", B, "http://127.0.0.1:9/tasks/mine?launch=L")
    assert (B, True) in desktop.client.shown  # on screen: the agent keeps its client
    desktop.close_requested("popout-1")
    assert desktop.display.did("close_window") == [("close_window", "popout-1")]
    assert desktop.client.shown[-1] == (B, False) and (B, "popout-1") not in desktop.views


def test_the_first_link_opens_its_org(tmp_path):
    d = make_desktop(tmp_path / "home", link=parse_link("tgzr://b.example/hub"))
    d.start()
    assert d.client.started == [B] and d.view(B).path == "/hub"


def test_what_a_page_may_not_load_goes_where_it_belongs(desktop):
    desktop.outside("https://example.org/")
    desktop.outside("mailto:a@example.org")
    desktop.outside("file:///etc/passwd")
    desktop.outside("javascript:alert(1)")
    assert [d[1] for d in desktop.display.did("open_url")] == ["https://example.org/", "mailto:a@example.org"]
    desktop.outside("tgzr://b.example/x")
    assert desktop.current == B


# -- the window and the tray ------------------------------------------------------------------


def state(d, visible=True, minimized=False, active=True):
    d.window_state(visible=visible, minimized=minimized, active=active)


def test_a_tray_click_hides_the_window_in_front_and_raises_it_otherwise(desktop):
    state(desktop)
    desktop.tray_click()
    assert desktop.display.did("hide") == [("hide", MAIN)] and desktop.client.shown[-1] == (A, False)
    desktop.tray_click()
    assert desktop.display.did("show") == [("show", MAIN)] and desktop.client.shown[-1] == (A, True)
    state(desktop)  # shown: it became the active one
    state(desktop, active=False)  # the click itself took the activation
    desktop.tray_click()
    assert len(desktop.display.did("hide")) == 2
    state(desktop)
    state(desktop, active=False)
    desktop.state.deactivated_at -= 5  # another program's window is in front
    desktop.tray_click()
    assert len(desktop.display.did("show")) == 2
    state(desktop, minimized=True, active=False)
    desktop.tray_click()
    assert len(desktop.display.did("show")) == 3


def test_the_tray_menu(desktop):
    state(desktop)
    assert [i.text for i in desktop.tray_items() if i.id] == [
        "Hide TGZR",
        "Alpha",
        "Beta",
        "Manage…",
        "Show the org rail",
        "Quit",
    ]
    assert [i.checked for i in desktop.tray_items() if i.id.startswith("org:")] == [True, False]
    desktop.tray_action("toggle")
    assert desktop.tray_items()[0].text == "Show TGZR"
    desktop.tray_action(f"org:{B}")
    assert desktop.current == B and desktop.on_screen()
    desktop.tray_action("manage")
    assert desktop.showing_manage and not any(i.checked for i in desktop.tray_items())


def test_the_rail_is_hidden_by_default_and_remembered(desktop, tmp_path):
    assert desktop.rail_hidden
    desktop.tray_action("rail")
    assert not desktop.rail_hidden and not make_desktop(tmp_path / "home").rail_hidden
    single = make_desktop(tmp_path / "home", single=True, org=A)
    single.start()
    assert single.rail_hidden and single.rail == [A] and "rail" not in [i.id for i in single.tray_items()]
    single.toggle_rail()
    assert single.rail_hidden and not make_desktop(tmp_path / "home").rail_hidden


def test_the_close_button_hides_to_the_tray(desktop):
    state(desktop)
    desktop.close_requested(MAIN)
    assert desktop.display.did("hide") and not desktop.display.did("quit") and desktop.client.forced == []


def test_without_a_tray_the_close_button_ends_the_desktop_and_leaves_the_agent(desktop):
    desktop.display.tray = False
    desktop.close_requested(MAIN)
    assert desktop.display.did("quit") and desktop.client.forced == []
    assert (A, False) in desktop.client.shown and (B, False) in desktop.client.shown


def test_names_come_from_the_orgs_and_an_unknown_one_shows_its_host(tmp_path):
    d = make_desktop(tmp_path / "home", orgs=((A, None), ("http://127.0.0.1:8081", None)))
    d.start()
    assert sorted(i.name for i in d.rail_items()) == ["127.0.0.1:8081", "a.example"]
    d = make_desktop(tmp_path / "home", orgs=(), fetch_info=lambda url, timeout: OrgInfo(url, "Gamma", "0.4"))
    d.start()
    assert d.rail_items()[0].name == "Gamma" and Home.open(tmp_path / "home").org(A).name == "Gamma"


def test_the_titles_say_the_development_modes(tmp_path):
    d = make_desktop(tmp_path / "home", reload=True, dev_repo="/x/tgzr.core")
    d.client.answer = {"reload": False}
    d.start()
    assert d.title_for("SH010") == "TGZR — SH010 (dev repo tgzr.core, reload mode)"
    assert "already running without --reload" in d.display.messages[0]
    assert "reload mode" in d.manage.view()["reload_note"]


# -- what org clients ask ----------------------------------------------------------------------


def host(d, op, **args):
    d.on_event("host", {"id": "r1", "org": A, "op": op, "args": args})


def test_host_requests(desktop, tmp_path):
    host(desktop, "set_title", title="SH010")
    host(desktop, "notify", body="hello")
    host(desktop, "open", target="https://example.org")
    host(desktop, "open", target="file:///etc/passwd")
    (tmp_path / "f.txt").write_text("x")
    host(desktop, "reveal", path=str(tmp_path / "f.txt"))
    assert desktop.display.did("set_title") == [("set_title", MAIN, "TGZR — SH010")]
    assert desktop.display.did("notify") == [("notify", "Alpha", "hello")]
    assert desktop.display.did("open_url") == [("open_url", "https://example.org")]
    assert desktop.display.did("reveal") == [("reveal", tmp_path)]  # the folder, never the file
    desktop.display.paths = ["/work/a.png"]
    host(desktop, "pick_files", filters=["Images (*.png)"], multiple=True)
    assert desktop.display.picks == [("files", "Alpha: choose files", ["Images (*.png)"])]
    assert desktop.client.replies == [("r1", ["/work/a.png"])]


@pytest.mark.parametrize("yes", [True, False])
def test_indexes_are_approved_in_tgzrs_own_window(desktop, yes):
    desktop.display.yes = yes
    host(desktop, "approve_indexes", indexes=[{"name": "own", "url": "https://pi.example/own"}])
    [(_title, text, detail, button)] = desktop.display.asked
    assert "Alpha" in text and "https://pi.example/own" in text and "Packages run on this computer" in detail
    assert button == "Approve" and desktop.client.replies == [("r1", yes)]
    assert desktop.display.did("show")  # brought to the front


# -- quitting ------------------------------------------------------------------------------------


def test_quit_waits_for_the_agent_and_says_what_is_closing(tmp_path, capsys):
    d = make_desktop(tmp_path / "home", pid=4242)
    d.start()
    d.pop_out(B)
    d.quit()
    assert d.client.forced == [False] and d.closing is not None and d.agent_pid == 4242
    assert d.views == {} and d.display.did("hide") and d.display.did("close_window") and not d.display.did("quit")
    row = {"org": A, "name": "Alpha", "state": "stopping"}
    d.on_event("closing", {"orgs": [row], "done": False})
    assert d.closing.lines == ["Alpha: closing…"]
    d.on_event("closing", {"orgs": [{**row, "state": "stopped"}], "done": True})
    assert d.closing.lines == ["Alpha: closed"] and "TGZR stops" in d.closing.title
    err = capsys.readouterr().err
    assert "tgzr: Alpha: closing…" in err and "tgzr: every org is closed" in err


def test_close_now_kills_then_quits_without_waiting(tmp_path):
    d = make_desktop(tmp_path / "home", pid=4242)
    d.start()
    d.quit()
    d.closing.force()
    assert d.client.forced == [False, True] and d.closing.button == "Quit without waiting"
    assert not d.display.did("quit")
    d.closing.force()
    assert d.display.did("quit") and d.client.forced == [False, True]


def test_ctrl_c_kills_and_a_second_one_quits_at_once(tmp_path):
    d = make_desktop(tmp_path / "home", pid=4242)
    d.start()
    d.interrupt()
    assert d.client.forced == [True] and not d.display.did("quit")
    d.interrupt()
    assert d.display.did("quit")


def test_quit_without_an_agent_ends_at_once(desktop):
    desktop.quit()
    assert desktop.display.did("quit") and desktop.closing is None


def test_quit_survives_a_failing_shutdown(tmp_path):
    d = make_desktop(tmp_path / "home", pid=4242)

    def gone(force=False):
        raise RuntimeError("the agent is gone")

    d.client.shutdown = gone
    d.quit()
    assert d.display.did("quit")


def test_the_rails_quit_asks_first(desktop):
    desktop.display.yes = False
    desktop.confirm_quit()
    assert desktop.client.forced == [] and "closes every org" in desktop.display.asked[0][1]
    desktop.display.yes = True
    desktop.confirm_quit()
    assert desktop.client.forced == [False]


# -- Manage ----------------------------------------------------------------------------------------


def test_manage_lists_orgs_environments_clients_and_settings(desktop):
    desktop.show_manage()
    v = desktop.manage.view()
    assert v["agent"] == "agent 0.306" and [o["org"] for o in v["orgs"]] == [A, B]
    assert v["environments"][0]["cells"] == ["h" * 16, "ready", "2.0 KB", "today", "pinned, ui"]
    desktop.on_event("clients", {"clients": [{"org": A, "name": "Alpha", "state": "running", "memory_mb": 210.4}]})
    assert desktop.manage.view()["clients"] == [["Alpha", "running", "210 MB", "", "", ""]]
    desktop.manage.do("save_settings", {"warm_clients": 99, "idle_minutes": 5, "warm_memory_mb": 10})
    assert desktop.client.settings == {"warm_clients": 20, "idle_minutes": 5.0, "warm_memory_mb": 10.0}
    desktop.client.health = lambda: {"ok": True}
    desktop.manage.do("refresh", {})
    assert desktop.manage.view()["agent"] == "agent version unknown"


def test_manage_adds_signs_in_and_removes_orgs(desktop):
    c = "https://c.example"
    desktop.manage.do("add_org", {"url": "c.example"})
    assert "must start with http" in desktop.display.told[-1] and c not in desktop.rail
    desktop.manage.do("add_org", {"url": f" {c}/ "})
    assert desktop.client.signed_in == [c] and desktop.current == c and desktop.home.has_org(c)
    desktop.display.yes = False
    desktop.manage.do("remove_org", {"org": c})
    assert c in desktop.rail
    desktop.display.yes = True
    desktop.manage.do("remove_org", {"org": c})
    assert desktop.client.stopped == [c] and c not in desktop.rail and not desktop.home.has_org(c)


def test_manage_decides_the_publishers(desktop):
    desktop.show_manage("publishers")
    assert "none was chosen" in desktop.manage.view()["policy"]["note"]
    desktop.manage.do("set_managed_by", {"org": A})
    p = desktop.manage.view()["policy"]
    assert p["note"].startswith("Managed by") and p["accepted"] == [["platform", "https://pkgs.example/simple"]]
    desktop.manage.do("set_managed_by", {"org": ""})
    assert desktop.client.managed_by is None and "you approve each index" in desktop.manage.view()["policy"]["note"]
    desktop.manage.do("approve_index", {"url": "nonsense"})
    assert desktop.client.approvals == {} and desktop.display.told
    desktop.manage.do("approve_index", {"url": "https://pi.example/simple"})
    assert [a["url"] for a in desktop.manage.view()["policy"]["approvals"]] == ["https://pi.example/simple"]
    desktop.manage.do("revoke_index", {"url": "https://pi.example/simple"})
    assert desktop.manage.view()["policy"]["approvals"] == []


def test_manage_pins_and_cleans_up(desktop):
    desktop.manage.do("pin", {"lock_hash": "h1"})
    desktop.manage.do("unpin", {"lock_hash": "h1"})
    assert desktop.client.pinned == [("h1", True), ("h1", False)]
    desktop.manage.do("clean_up", {})
    assert desktop.display.told == ["Removed 2 environment(s), 3.0 MB"]


def test_an_agent_error_is_told_and_only_known_actions_run(desktop):
    def fail(org):
        raise AgentError("no keyring", 500)

    desktop.client.sign_out = fail
    desktop.manage.do("sign_out", {"org": A})
    assert desktop.display.told == ["no keyring"]
    with pytest.raises(ValueError, match="no action"):
        desktop.manage.do("refresh_", {})

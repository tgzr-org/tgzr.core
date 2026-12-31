"""The tgzr command without a display: dispatch, flags, deep links, --web."""

from __future__ import annotations

import pytest
from tgzr.edge.desktop_common import cli
from tgzr.edge.desktop_common.cli import DesktopOptions, UsageError, orgs_to_open, parse_options, split_home, with_path
from tgzr.edge.desktop_common.deeplink import DeepLinkError, allowed_navigation, clipboard_allowed, parse_link


def main(argv, run=lambda *_a, **_k: pytest.fail("no window here")):
    return cli.main(argv, window=cli.DesktopWindow("tgzr.edge.desktop_test", run))


def test_agent_subcommands_are_dispatched(monkeypatch):
    seen = []
    from tgzr.edge.agent import cli as agent_cli

    monkeypatch.setattr(agent_cli, "main", lambda argv: seen.append(argv) or 7)
    assert main(["--home-dir", "H", "envs", "list"]) == 7
    assert main(["signin", "--org", "u"]) == 7
    assert seen == [["--home-dir", "H", "envs", "list"], ["signin", "--org", "u"]]
    # The policy commands too (V3-D26): an unmanaged home approves publishers, or names its org.
    seen.clear()
    assert main(["approve", "https://pkgs.example/simple"]) == 7
    assert main(["managed-by", "https://studio.example"]) == 7
    assert seen == [["approve", "https://pkgs.example/simple"], ["managed-by", "https://studio.example"]]


def test_split_home():
    assert split_home(["--home-dir=X", "--web"]) == ("X", ["--web"])
    assert split_home(["--org", "u", "--home-dir", "Y"]) == ("Y", ["--org", "u"])
    with pytest.raises(UsageError):
        split_home(["--home-dir"])


def test_flags(tmp_path):
    o = parse_options(["--single", "--org", "https://a.example/", "--dev-repo", str(tmp_path)], str(tmp_path / "h"))
    assert o.single and o.org == "https://a.example" and o.dev_repo == str(tmp_path.resolve())
    assert o.home == (tmp_path / "h").absolute()
    assert o.start_options() == {"window": "none", "desktop": True, "dev_repo": str(tmp_path.resolve())}
    w = parse_options(["--web", "--reload"], str(tmp_path))
    assert w.start_options() == {"window": "browser", "desktop": False, "reload": True}
    r = parse_options(["--reload", "--org", "https://a.example"], str(tmp_path))  # reload in the window
    assert r.start_options() == {"window": "none", "desktop": True, "reload": True}
    for bad in (
        ["--headless", "--web"],
        ["--headless", "--reload"],
        ["--single", "--web"],
        ["--org", "ftp://x"],
        ["mailto:x"],
    ):
        with pytest.raises(UsageError):
            parse_options(bad, str(tmp_path))


def test_org_by_name(tmp_path):
    from tgzr.edge.home_manager import Home

    with pytest.raises(UsageError, match="not a tgzr home yet"):
        parse_options(["--org", "Acme"], str(tmp_path / "none"))
    home = Home.create(tmp_path / "h")
    home.add_org("http://localhost:8000", "Acme")
    home.add_org("https://b.example", "Studio")
    home.add_org("https://c.example", "Studio")
    assert parse_options(["--web", "--org", " acme "], str(tmp_path / "h")).org == "http://localhost:8000"
    with pytest.raises(UsageError, match=r"no org named 'Nope' .*\(known: Acme, Studio\)"):
        parse_options(["--org", "Nope"], str(tmp_path / "h"))
    with pytest.raises(UsageError, match="several orgs are named 'Studio'"):
        parse_options(["--org", "Studio"], str(tmp_path / "h"))


def test_bad_usage_returns_2(capsys):
    assert main(["--headless", "--reload"]) == 2  # refused before anything runs
    assert main(["self", "downgrade"]) == 2


def test_headless_runs_the_agent(monkeypatch, tmp_path):
    from tgzr.edge.agent import cli as agent_cli
    from tgzr.edge.desktop_common import directory

    monkeypatch.setattr(directory, "fetch_default_org", lambda: None)  # a new home: no default org

    seen = []
    monkeypatch.setattr(agent_cli, "main", lambda argv: seen.append(argv) or 0)
    assert main(["--home-dir", str(tmp_path), "--headless"]) == 0
    assert seen == [["--home-dir", str(tmp_path.absolute()), "agent"]]


def test_deep_links():
    page = parse_link("tgzr://acme.tgzr.net/tasks/mine")
    assert (page.host, page.kind, page.app, page.page) == ("acme.tgzr.net", "page", "tasks", "mine")
    assert page.client_path() == "/tasks/mine"
    ctx = parse_link("tgzr://localhost:8000/context/ent-42")
    assert (ctx.kind, ctx.entity_id) == ("context", "ent-42")
    assert ctx.client_path() == "/_tgzr/context/ent-42"
    assert ctx.org_url(["http://localhost:8000", "https://b.example"]) == "http://localhost:8000"
    assert page.org_url([]) == "https://acme.tgzr.net"
    # An unknown loopback host: a development org on this machine, plain http.
    assert parse_link("tgzr://127.0.0.1:8082").org_url([]) == "http://127.0.0.1:8082"
    assert parse_link("tgzr://localhost:8000").org_url([]) == "http://localhost:8000"
    assert parse_link("tgzr://[::1]:8000").org_url([]) == "http://[::1]:8000"
    assert parse_link("tgzr://127.0.0.1:8443").org_url(["https://127.0.0.1:8443"]) == "https://127.0.0.1:8443"
    assert parse_link("tgzr://192.168.1.10:8082").org_url([]) == "https://192.168.1.10:8082"
    assert parse_link("tgzr://acme.tgzr.net").client_path() == "/"
    assert not page.new_window and not ctx.new_window
    assert parse_link("tgzr://acme.tgzr.net?window=new").new_window
    assert parse_link("tgzr://acme.tgzr.net/tasks/mine?window=new").new_window
    newctx = parse_link("tgzr://a/context/e1?window=new")
    assert newctx.new_window and newctx.client_path() == "/_tgzr/context/e1"
    for bad in ("https://acme/x", "tgzr:///x", "tgzr://a/context", "tgzr://a/context/1/2"):
        with pytest.raises(DeepLinkError):
            parse_link(bad)


def test_with_path_keeps_the_launch_token():
    assert with_path("http://127.0.0.1:5/?launch=T", "/tasks/mine") == "http://127.0.0.1:5/tasks/mine?launch=T"
    assert (
        with_path("http://127.0.0.1:5/?launch=T", "/tasks/mine?tab=open")
        == "http://127.0.0.1:5/tasks/mine?tab=open&launch=T"
    )


def test_navigation_control():
    assert allowed_navigation("http://127.0.0.1:5", "http://127.0.0.1:5/x")
    assert allowed_navigation("http://127.0.0.1:5", "about:blank")
    assert not allowed_navigation("http://127.0.0.1:5", "http://127.0.0.1:6/x")
    assert not allowed_navigation("http://127.0.0.1:5", "https://evil.example/")
    assert not allowed_navigation("", "http://127.0.0.1:5/")


def test_only_the_client_origin_gets_the_clipboard():
    assert clipboard_allowed("http://127.0.0.1:5", "http://127.0.0.1:5/")
    assert clipboard_allowed("http://127.0.0.1:5", "http://127.0.0.1:5")
    assert not clipboard_allowed("http://127.0.0.1:5", "http://127.0.0.1:6/")
    assert not clipboard_allowed("http://127.0.0.1:5", "https://evil.example/")
    assert not clipboard_allowed("", "http://127.0.0.1:5/")


def test_orgs_to_open(tmp_path):
    known = ["https://a.example", "https://b.example"]
    o = DesktopOptions(home=tmp_path)
    assert orgs_to_open(o, known) == (known, "https://a.example")
    cli.remember_org(tmp_path, "https://b.example")
    assert orgs_to_open(o, known)[1] == "https://b.example"
    single = DesktopOptions(home=tmp_path, single=True, org="https://c.example")
    assert orgs_to_open(single, known) == (["https://c.example"], "https://c.example")
    linked = DesktopOptions(home=tmp_path, link=parse_link("tgzr://a.example/x"))
    assert orgs_to_open(linked, known)[1] == "https://a.example"


def test_self_update():
    calls = []
    assert cli.self_update({}, run=calls.append) == 2
    assert cli.self_update({"PYAPP": "C:/tgzr.exe"}, run=lambda argv: calls.append(argv) or 0) == 0
    assert calls == [["C:/tgzr.exe", "self", "update"]]


class FakeAgent:
    def __init__(self, reload=False):
        self.started = []
        self.shown = []
        self.reload = reload

    def start_client(self, org, **opts):
        self.started.append((org, opts))
        return {
            "origin": "http://127.0.0.1:9",
            "launch_url": "http://127.0.0.1:9/?launch=L",
            "message": "",
            "reload": self.reload,
        }

    def client_shown(self, org, shown):
        self.shown.append((org, shown))


def test_web_mode_opens_browser_tabs(tmp_path):
    opened = []
    agent = FakeAgent()
    opts = parse_options(["--web", "--org", "https://a.example", "tgzr://a.example/context/e1"], str(tmp_path))
    assert cli.run_web(opts, agent, open_url=opened.append) == 0
    assert agent.started == [("https://a.example", {"window": "browser", "desktop": False})]
    assert opened == ["http://127.0.0.1:9/_tgzr/context/e1?launch=L"]
    assert agent.shown == [("https://a.example", True)]  # not stopped as an idle hidden client


class SignedOutAgent(FakeAgent):
    """Refuses to start an org until it is signed in; then maybe the org refuses the user."""

    def __init__(self, member=True):
        super().__init__()
        self.member = member
        self.signed_in = []

    def sign_in(self, org):
        self.signed_in.append(org)

    def start_client(self, org, **opts):
        from tgzr.edge.agent import AgentError

        if not self.signed_in:
            raise AgentError("not signed in", 401, {"error": "not signed in", "code": "not_signed_in"})
        if not self.member:
            detail = "bob@x.example is not a member of this org"
            raise AgentError("refused", 502, {"error": "refused", "code": "membership_required", "detail": detail})
        return super().start_client(org, **opts)


def test_web_mode_signs_in_an_org_never_opened_here(tmp_path, monkeypatch, capsys):
    opts = parse_options(["--web", "--org", "https://a.example"], str(tmp_path))
    agent, opened = SignedOutAgent(), []
    assert cli.run_web(opts, agent, open_url=opened.append) == 0
    assert agent.signed_in == ["https://a.example"] and len(opened) == 1
    assert "sign in to https://a.example in your browser" in capsys.readouterr().err

    stranger = SignedOutAgent(member=False)
    monkeypatch.setattr(cli, "_agent_client", lambda home: stranger)
    assert main(["--home-dir", str(tmp_path), "--web", "--org", "https://a.example"]) == 1
    err = capsys.readouterr().err
    assert "need an invitation" in err and "bob@x.example is not a member" in err
    assert stranger.signed_in == ["https://a.example"]  # asked once


def test_reload_warns_when_the_running_client_does_not_reload(tmp_path, capsys):
    opts = parse_options(["--web", "--reload", "--org", "https://a.example"], str(tmp_path))
    assert cli.run_web(opts, FakeAgent(reload=False), open_url=lambda _u: None) == 0
    assert "already running without --reload" in capsys.readouterr().err
    assert cli.run_web(opts, FakeAgent(reload=True), open_url=lambda _u: None) == 0
    assert "--reload" not in capsys.readouterr().err
    assert cli.not_reloading(parse_options([], str(tmp_path)), "o", {"reload": False}) == ""  # not asked


def test_run_hands_a_link_to_the_running_desktop(monkeypatch, tmp_path):
    class Agent:
        def desktop_open(self, link):
            self.link = link
            return True

    a = Agent()
    monkeypatch.setattr(cli, "_agent_client", lambda home: a)
    assert main(["--home-dir", str(tmp_path), "tgzr://a.example/tasks"]) == 0
    assert a.link == "tgzr://a.example/tasks"


def test_scheme_entries(monkeypatch, capsys):
    import sys

    from tgzr.edge.desktop_common import scheme

    monkeypatch.delenv("PYAPP", raising=False)
    assert scheme.command("tgzr.edge.desktop_test") == [sys.executable, "-m", "tgzr.edge.desktop_test"]
    assert scheme.main([]) == 2 and "usage" in capsys.readouterr().err
    assert scheme.main(["tgzr.edge.desktop_test"]) == 0 and "tgzr.edge.desktop_test" in capsys.readouterr().out

    entries = scheme.windows_entries(["C:/tgzr.exe"])
    assert entries[r"Software\Classes\tgzr\shell\open\command"] == '"C:/tgzr.exe" "%1"'
    assert "x-scheme-handler/tgzr" in scheme.linux_desktop_entry(["/usr/bin/tgzr"])


def test_help_lists_home_dir_and_every_command(capsys):
    with pytest.raises(SystemExit) as e:
        cli._parser().parse_args(["--help"])
    assert e.value.code == 0
    out = capsys.readouterr().out
    assert "--home-dir PATH" in out and "TGZR_HOME" in out
    for name in cli.AGENT_COMMANDS:
        assert f"\n  {name} " in out, name
    assert "self update" not in out  # PyApp's, pinned to the built version (see the WORKLOG)
    with pytest.raises(SystemExit) as e:  # through main too: --home-dir first is fine
        main(["--home-dir", "x", "--help"])
    assert e.value.code == 0 and "--home-dir PATH" in capsys.readouterr().out


def test_agent_command_options_are_documented(capsys):
    with pytest.raises(SystemExit):
        main(["signin", "--help"])
    assert "the org's URL" in capsys.readouterr().out


def test_startup_callbacks_run_once_and_their_errors_are_ignored():
    from tgzr.edge.desktop_common import startup

    seen = []
    startup.when_shown(lambda: 1 / 0)
    startup.when_shown(lambda: seen.append(1))
    startup.shown()
    startup.shown()
    assert seen == [1]

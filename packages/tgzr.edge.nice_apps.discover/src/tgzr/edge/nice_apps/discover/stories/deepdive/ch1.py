"""Chapter 1 of the Tech Deep Dive: Getting TGZR.

From the first download to an open org: the ``tgzr`` executable and its launcher, what updates
and how, the home folder, the desktop window, one client process per org, adding an org,
signing in and the token broker, the local agent, and the developer mode.
"""

from __future__ import annotations

from ...deck import Slide, SlideContext
from .dkit import Edge, Node, chapter, concept, diagram, split, stack

# -- 1. the chapter ---------------------------------------------------------------------------


def divider(s: SlideContext) -> None:
    chapter(
        s,
        1,
        "Getting TGZR",
        "From the first download to an open org: the executable, the desktop, the agent and signing in.",
        [
            "the tgzr executable",
            "updates",
            "the home folder",
            "the desktop window",
            "one client per org",
            "adding an org",
            "signing in",
            "the token broker",
            "the local agent",
            "developer mode",
        ],
    )


DIVIDER_NOTES = """
This chapter follows a member from the download to an open org, and explains every piece of
the **desktop side** they meet on the way.

- The `tgzr` **executable**: one file, Python inside, a launcher that installs the desktop on
  the first run.
- **Updates**: what updates by downloading a new executable, what the org updates, what the
  user adds.
- The **home folder**: where everything of a member lives on a computer.
- The **desktop window**: the org rail, the Manage view, one web view per org.
- **One client process per org**, started and kept warm by the agent.
- **Adding an org** and **signing in** with OIDC and PKCE, once per org for every tool.
- The **local agent**: the token broker, the environment store, runs in context, the org
  clients; and the **developer mode** (`--dev-repo`, `--reload`, `--web`).

The next chapter opens one of these org clients and looks at the apps inside it.
"""

# -- 2. the map -------------------------------------------------------------------------------


def desktop_map(s: SlideContext) -> None:
    s.title("The desktop side, on one slide")
    w, h = 340, 110
    nodes = [
        Node(
            "exe",
            "tgzr executable",
            180,
            240,
            w,
            h,
            icon="download",
            sub="PyApp, Python inside",
            info="The one file a member downloads. It embeds Python and installs only the launcher, "
            "tgzr.edge.bootstrap.",
        ),
        Node(
            "launcher",
            "Launcher",
            180,
            470,
            w,
            h,
            icon="spark",
            sub="tgzr.edge.bootstrap",
            info="First run: installs the desktop's window at the executable's version with uv, behind a "
            "splash. Later runs: starts the desktop at once, in the same process.",
        ),
        Node(
            "desktop",
            "Desktop window",
            180,
            700,
            w,
            h,
            icon="window",
            sub="tgzr.edge.desktop_qt or _rust",
            info="With a Qt or a Rust window: the org rail, the Manage view, one web view and one web "
            "profile per open org.",
        ),
        Node(
            "home",
            "Home folder",
            790,
            240,
            w,
            h,
            icon="folder",
            sub="~/tgzr_home",
            info="Everything of the member on this computer: the orgs, the apps' files, the agent's "
            "state, the environments by lock hash, the desktop's web profiles.",
            step=2,
        ),
        Node(
            "agent",
            "Local agent",
            790,
            470,
            w,
            h,
            icon="laptop",
            sub="tgzr.edge.agent",
            info="One per user and computer, HTTP on 127.0.0.1: token broker, environment store, runs in "
            "an entity's context, and the org clients (start, keep warm, stop, badges).",
            step=2,
            accent=True,
        ),
        Node(
            "keyring",
            "OS keyring",
            790,
            700,
            w,
            h,
            icon="key",
            sub="one entry per org and home",
            info="The refresh tokens, owned by the agent alone (V3-D14). Nothing secret is written in the home.",
            step=2,
        ),
        Node(
            "client_a",
            "Org client",
            1400,
            240,
            w,
            h,
            icon="app",
            sub="first org",
            info="One process per org (tgzr.edge.nice_client), in that org's UI environment: its own "
            "apps and versions. The window shows it in a web view.",
            step=3,
        ),
        Node(
            "client_b",
            "Org client",
            1400,
            470,
            w,
            h,
            icon="app",
            sub="second org",
            info="Another org, another process and another environment. Recently used clients stay "
            "warm, so switching back is instant (V3-D35).",
            step=3,
        ),
        Node(
            "idp",
            "Identity provider",
            1400,
            700,
            w,
            h,
            icon="person",
            sub="OIDC, PKCE",
            info="The org names its OIDC issuer in its public /info. The agent signs the member in "
            "there, through the system browser, once per org.",
            step=4,
        ),
    ]
    edges = [
        Edge("exe", "launcher", "first run"),
        Edge("launcher", "desktop", "installs, starts"),
        Edge("desktop", "agent", "local API", step=2, both=True),
        Edge("agent", "home", "state, envs", step=2),
        Edge("agent", "keyring", "tokens", step=2),
        Edge("agent", "client_a", "spawns", step=3),
        Edge("agent", "client_b", "spawns", step=3),
        Edge("agent", "idp", "sign in", step=4, dashed=True),
    ]
    diagram(s, nodes, edges)
    s.text("Hover a box for what it is.", 160, 945, 1600, size=22, align="center", classes="opacity-60", step=4)


MAP_NOTES = """
The desktop side in four layers, one per step.

1. **What the member runs.** The `tgzr` executable is a PyApp binary with Python embedded. On
   the first run it installs the launcher (`tgzr.edge.bootstrap`), which installs the desktop
   (`tgzr.edge.desktop_qt` or `tgzr.edge.desktop_rust`) at the executable's own version, then starts it.
2. **What runs underneath.** The desktop talks to the **local agent** (`tgzr.edge.agent`) over
   its local HTTP API. The agent keeps its state and the Python environments in the **home
   folder**, and the refresh tokens in the **OS keyring**.
3. **The orgs.** The agent spawns **one client process per org** (`tgzr.edge.nice_client`), each
   in the UI environment its org decided (a lock hash, V3-D22). The window shows each one in a
   web view of its own (V3-D21, V3-D96).
4. **Signing in.** The agent signs the member in at each org's identity provider, with OIDC and
   PKCE, and hands short-lived access tokens to every process that needs them.

The org server itself, its modules and its event log are the subject of later chapters; the
deck's system map shows how the two sides meet.
"""

# -- 3. the executable ------------------------------------------------------------------------


def executable(s: SlideContext) -> None:
    concept(
        s,
        "The tgzr executable",
        subtitle="One file to download; Python is inside",
        used=[
            "Download `tgzr-qt-...` or `tgzr-rust-...` and run it",
            "First run: a splash while the desktop installs",
            "Next runs: the desktop opens at once",
            "Commands print to the console: `tgzr signin`, `tgzr envs`...",
            "`tgzr --help` lists every option and command",
            "A new home opens the org directory's default org",
        ],
        built=[
            "A PyApp executable with Python embedded",
            "It installs only `tgzr.edge.bootstrap`: standard library and uv",
            "The launcher installs its window at its own version",
            "A Tk splash in its own process, closed when the window shows",
            "Two first starts at once install once (an install lock)",
        ],
        dev=[
            "Built by `packaging/pyapp/build.py` (cargo, PyApp)",
            "The index: `--index-url` at build, else `TGZR_INDEX_URL`",
            "`TGZR_NO_SPLASH=1`: the install's progress on the console",
            "A failed install shows uv's error and `tgzr-install.log`",
            "`tgzr self update`: the newest version, same window",
        ],
    )


EXECUTABLE_NOTES = """
**How it is used.** A member downloads one file, `tgzr-qt-<version>-<system>-<machine>` or
`tgzr-rust-<version>-...` (`.exe` on Windows), and runs it: the same desktop with a Qt or a Rust window. The first run shows a splash (the TGZR logo, a spinner and the
installer's current step) while the desktop installs; later runs open the desktop at once.
A new home, started without `--org`, opens the default org of the TGZR org directory
(`directory.public.tgzr.net`), read once; if the directory cannot be read, a dialog says so over
"Add an org", and the next start tries again.
Commands (`tgzr signin`, `tgzr signout`, `tgzr envs`...) and `--headless` show the progress on the
console instead.

**How it is built.** The executable is built with **PyApp** (`packaging/pyapp/build.py`) with
Python embedded (`PYAPP_DISTRIBUTION_EMBED`), so nothing is downloaded before the splash can
show. PyApp installs only the launcher, `tgzr.edge.bootstrap`, which needs the standard library
and uv. The launcher then installs the window (`tgzr.edge.desktop_qt` or `tgzr.edge.desktop_rust`)
**at its own version** with uv, from the
package index baked in at build time (`--index-url`, `--find-links`), else `TGZR_INDEX_URL`, else
the tgzr beta index. The splash is a small Tk process fed by the launcher; it stays until the
desktop's window is shown. Two first starts at the same time install once: the second waits for
the first's install lock.

**For developers.** Once installed, `tgzr` behaves exactly as `python -m` with its window's package.
`TGZR_NO_SPLASH=1` sends the install's progress to the console; a failed install shows uv's error
and the log `<environment>/tgzr-install.log`. Each version installs in its own PyApp folder.
"""

# -- 4. updates -------------------------------------------------------------------------------


def updates(s: SlideContext) -> None:
    s.title("What updates, and how")
    stack(
        s,
        [
            (
                "The executable, the desktop and the agent",
                "`tgzr self update`",
                "The executable installs its launcher, the launcher installs the desktop at the same version, "
                "and the desktop depends on the agent. `tgzr self update` installs the newest of all three, "
                "with the same window, once TGZR is closed.",
            ),
            (
                "Each org's client",
                "the org's UI lock: built in the background, then Restart",
                "The org answers with a UI lock (V3-D22). When it changes, the agent builds the new "
                "environment as 'pending'; the client's header says 'update available', then 'restart to "
                "update'; Manage > Updates restarts into it. The previous environment stays as a fallback.",
            ),
            (
                "Your own packages",
                "Manage > Packages, or the hub: an overlay on the org's lock",
                "The agent resolves the member's own packages with the org's UI lock as constraints and "
                "builds the next environment in the background; it applies after a restart. The org's "
                "apps cannot be replaced from there.",
            ),
        ],
        y=250,
        h=170,
        gap=40,
    )
    s.text("Hover a layer for the details.", 160, 920, 1600, size=22, align="center", classes="opacity-60", step=3)


UPDATES_NOTES = """
Three things change on a member's computer, each in its own way.

**The executable, the desktop and the agent** share one version: the executable pins its launcher,
the launcher installs its window (`tgzr.edge.desktop_qt` or `tgzr.edge.desktop_rust`) at that
version, and the desktop depends on `tgzr.edge.agent` and `tgzr.edge.home_manager`. **`tgzr self
update`** installs the newest version in the executable's folder, with the same window; it refuses
while TGZR runs. Executables made before it was repaired only reinstall their own version: download
a new one once.

**Each org's client** runs in the UI environment its org decided: the org answers
`edge_requirements` with a **lock** (V3-D22), and the agent builds environments by lock hash
(V3-D20). The agent keeps, per org, a chain in `<home>/agent/ui/<org>.json`: `current`,
`previous` (the fallback), `failing` and `pending`. A new lock is built in the background as
`pending`; the client checks by itself and its header shows "update available", then "restart to
update". **Manage > Updates** restarts the client into it. Nothing switches without the user.

**The member's own packages** (Manage > Packages, the hub) are an overlay: the agent resolves them
with the org's lock as constraints; the result applies after a restart. Org modules are updated by
the org's admin, on the server (later chapters).
"""

# -- 5. the home folder -----------------------------------------------------------------------

HOME_TREE = """
~/tgzr_home/
  tgzr_home.json          marks the folder as a home
  orgs/<org slug>/        one folder per org
    org.json              its URL and name
    people/<person>/      one person's: apps/<app>/, with
      documents/          their user documents (synced)
    apps/<app>/           the computer's, shared
  agent/                  instance.json, logs/, runs/, ui/
  envs/<ab>/<lock hash>/  environments, built once
  desktop/                window state, web profiles
  cache/                  the hub's cache
"""


def home_folder(s: SlideContext) -> None:
    split(
        s,
        "The home folder",
        [
            "One per member and computer: `--home-dir` > `TGZR_HOME` > `~/tgzr_home`",
            "Only `tgzr.edge.home_manager` writes the home's own files",
            "An org's folder is named from its URL: host, port and a hash",
            "Apps keep each person's files apart",
            "Environments are shared by every org: one per lock hash",
            "No secret on disk: tokens are in the OS keyring",
        ],
        HOME_TREE,
        lang="text",
        caption="the home, as the desktop leaves it",
        size=26,
        left_w=700,
        code_size=21,
    )


HOME_NOTES = """
**How it is used.** Each member has a **home** folder per computer: `--home-dir`, else
`TGZR_HOME`, else `~/tgzr_home`. A development home (`tgzr --home-dir ~/tgzr_home_dev`) keeps
experiments away from the daily one. Members never edit it by hand.

**How it is built.** `tgzr.edge.home_manager` is the only code that reads or writes the home's
internal files (`tgzr_home.json`, `orgs/<slug>/org.json`). An org's folder is its **slug**: the
host and port, made file-system safe, plus a short hash of the full URL, so two orgs on one host
never collide. The agent keeps its own state under `agent/`: `instance.json` (only its port and
pid), `logs/agent.log`, `runs/<id>` (every run's record, output and result) and `ui/<org>.json`
(the UI environment chain). Environments live under `envs/<first two characters>/<lock hash>/`
and are never modified once built; the agent's garbage collector removes the least recently used
ones above 20 GB. The desktop keeps its window state and one Qt web profile per org under
`desktop/`.

**For developers.** An app stores its files under `app.context.runtime.apps_dir() / app.name`,
that is `<home>/orgs/<org>/people/<person>/apps/<app>`; its `documents/` subfolder belongs to user
documents (chapter 2). People may share a home: only what is nobody's own, such as where a program
is installed, goes to `computer_apps_dir()` (`<home>/orgs/<org>/apps`). Never write anywhere else in
the home. Secrets are never written there: refresh tokens are in the OS keyring.
"""

# -- 6. the desktop window --------------------------------------------------------------------


def desktop_window(s: SlideContext) -> None:
    concept(
        s,
        "The desktop window",
        subtitle="One window, one rail, every org",
        used=[
            "The org rail: one button per org, with its attention badge",
            "Click shows the org; middle-click or Pop out: its own window",
            "The gear opens Manage: connections, environments, agent",
            "Close hides TGZR in the tray; Quit stops the agent too",
            "`tgzr://` links open an org, a page or a context",
        ],
        built=[
            "Two windows: Qt (V3-D21), or Rust on the system's engine (V3-D96)",
            "One web view per open org, one web profile per org",
            "Cookies and storage are isolated per org",
            "A view loads only its client; other links go to the browser",
            "One desktop per home: a second `tgzr` hands over and exits",
            "Badges come from the agent, even with no client running",
        ],
        dev=[
            "`tgzr --org <url or name>`: open that org",
            "`tgzr --single --org <url>`: one org, no rail",
            "`tgzr --headless`: the agent only (servers)",
            "`tgzr://<host>/context/<entity id>`: sets the context",
            "`?window=new`: the link opens in a window of its own",
        ],
    )


WINDOW_NOTES = """
**How it is used.** One window, **TGZR**. On the left, the **org rail**: one button per org of
the home, with the org's name and its **attention badge** (assigned tasks, unread messages...).
A click shows that org; a middle-click or **Pop out** opens it in a window of its own, for two
orgs side by side. The **+** adds an org; the gear opens the **Manage view**: Connections,
Environments, Publishers, Agent, and Settings (warm clients, idle time, memory). The rail can be
hidden (remembered). Closing the window only hides TGZR in the tray; the tray's **Quit** stops
the desktop and the agent, which stops every org client.

**How it is built.** There are two windows for the same desktop. `tgzr.edge.desktop_qt` is a
PySide6 application with **Qt WebEngine** (V3-D21). `tgzr.edge.desktop_rust` is a small Rust program
(Tauri) on the web engine the system has: WebView2 on Windows, WebKitGTK on Linux (V3-D96). What
they share is in `tgzr.edge.desktop_common`. Both have one web view and one profile folder per org,
so cookies and storage never mix between orgs. A view only loads its own client's origin; any
other link opens in the system browser. One desktop runs per home: a second `tgzr`, or a clicked
`tgzr://` link, hands over to the running one through the agent (`POST /desktop/open`) and exits.

**For developers.** `tgzr://<host>` shows an org, `tgzr://<host>/<app>/<page>` a page,
`tgzr://<host>/context/<entity id>` sets the context;
`?window=new` opens any of them in its own window. `python -m
tgzr.edge.desktop_common.scheme --register <window package>` registers the scheme for the current user.
"""

# -- 7. one client per org --------------------------------------------------------------------


def clients(s: SlideContext) -> None:
    concept(
        s,
        "One client process per org",
        subtitle="Started, kept warm and stopped by the agent",
        used=[
            "Each org runs its own client: its own apps and versions",
            "Back to a recent org: instant, its client stayed warm",
            "A crashed client shows **Restart**",
            "Manage > Preferences: warm clients, idle minutes, memory",
        ],
        built=[
            "The agent spawns `python -m tgzr.edge.nice_client`",
            "...in the org's UI environment, a lock hash (V3-D22)",
            "It waits for the client's ready call, then gives a launch link",
            "A failed start falls back once to the previous environment",
            "Warm: 3 hidden clients, 20 idle minutes, 1024 MB (V3-D35)",
            "Never stopped while shown",
        ],
        dev=[
            "`GET /clients`: each org's state, badge, pending update",
            "`POST /clients/{org}/start` and `/stop`",
            "A client knows only its own org",
            "`python -m tgzr.edge.nice_client --check`: the plugin report",
            "Badges: each module's `attention`, summed by `org.attention`",
        ],
    )


CLIENTS_NOTES = """
**How it is used.** Every org is its own **client process**, with the apps and versions that org
decided. Switching between recent orgs is instant because their clients stay **warm**. When a
client crashes, its view shows **Restart**.

**How it is built.** The agent's client manager (`tgzr.edge.agent.clients`, V3-D21, V3-D22,
V3-D35) starts a client in four moves: it refreshes the org's **UI lock** (the org's
`edge_requirements` answer, plus the member's own packages as an overlay), ensures that
environment in its store, spawns `python -m tgzr.edge.nice_client --window none --org <url>` with
per-process secrets, and waits for the client's ready call (`POST /clients/ready`). The desktop
then gets a one-time launch link for its web view. A start that fails falls back once to the
`previous` environment and marks the failing hash.

**Warm clients** (V3-D35): at most `warm_clients` hidden clients (3), each stopped after
`idle_minutes` (20) without a view, and over `warm_memory_mb` (1024) in total the least recently
used hidden client is stopped. A shown client is never stopped.

**Badges without a client:** the agent keeps one light event subscription per signed-in org and,
on wake-ups, asks the optional `org.attention` query, which sums each module's `attention`
function for the member.

**For developers.** `GET /clients` lists every org with its state, badge, `pending` environment
and `signed_in`; `--check` prints the client's plugin report as JSON.
"""

# -- 8. adding an org -------------------------------------------------------------------------


def adding(s: SlideContext) -> None:
    concept(
        s,
        "Adding an org",
        subtitle="An org is a URL; the desktop does the rest",
        used=[
            "The rail's **+**, or Manage > Connections > **Add an org…**",
            "`tgzr --org <url>`: adds the org if it is new, then opens it",
            "A `tgzr://<host>` link, from a page or a message",
            "Without a rail (`--single`, `--web`): the Orgs Connections app",
            "Signing in follows at once, in the browser",
        ],
        built=[
            "The home gets `orgs/<slug>/org.json`: the URL and the name",
            "The name comes from the org's public `/info`, at each start",
            "The first org added manages the publishers (V3-D26)",
            "The agent asks the org for its UI lock, builds the client",
            "Remove: the client stops, the org leaves the home",
        ],
        dev=[
            "Orgs Connections calls the agent: `GET /clients`, `/signin`",
            "From an app: the Host service opens `tgzr://<host>`",
            'Outside the desktop: `agent.start_client(url, "browser")`',
            "`tgzr managed-by <org url>|none`, `tgzr approve <index url>`",
            "Give members Orgs Connections with `edge_requirements`",
        ],
    )


ADDING_NOTES = """
**How it is used.** An org is a URL. A member adds it with the rail's **+** (Manage >
Connections > **Add an org…**), with `tgzr --org <url>` (which adds the org if it is new and opens
it), or by clicking a `tgzr://<host>` link. Signing in follows at once. A client without a rail
(`tgzr --single`, `tgzr --web`) lists the home's orgs with the **Orgs Connections** app
(`tgzr.edge.nice_apps.orgs_connections`): a card per org, click to open, a menu to open in a new
window or a browser, sign in or out, or stop its client, and a form to add one.

**How it is built.** The home records the org in `orgs/<slug>/org.json`; the org's name is read
from its public `/info` at each start. The **first org added manages the computer**: its
publisher policy decides which package indexes any environment may be built from (V3-D26).
Change it with `tgzr managed-by <org url>` or `none`; on an unmanaged computer, the user approves
indexes with `tgzr approve <index url>`. The Manage view's Publishers tab shows both.

**For developers.** Orgs Connections goes through the agent only: `GET /clients`,
`POST /clients/{org}/start` and `/stop`, `POST /signin`, `POST /signout`. In the desktop, an app
opens another org with the Host service: `host.get().open("tgzr://<host>")` (add `?window=new`
for its own window). Elsewhere, `app.context.agent.start_client(url, "browser")` returns a
`launch_url` to open. An org gives its members the app through a module's `edge_requirements`.
"""

# -- 9. signing in ----------------------------------------------------------------------------


def signing_in(s: SlideContext) -> None:
    s.title("Signing in: OIDC with PKCE, once per org")
    w, h = 340, 120
    nodes = [
        Node(
            "client",
            "Org client",
            180,
            250,
            w,
            h,
            icon="app",
            sub="Sign in button",
            info="The client never handles a password nor a refresh token: it asks the agent (POST /signin) and waits.",
        ),
        Node(
            "agent",
            "Local agent",
            790,
            250,
            w,
            h,
            icon="laptop",
            sub="token broker",
            info="Reads the org's /info (issuer, client id, scopes), runs the authorization code flow with "
            "PKCE and a loopback redirect on 127.0.0.1, stores the tokens.",
            accent=True,
        ),
        Node(
            "browser",
            "System browser",
            1400,
            250,
            w,
            h,
            icon="globe",
            sub="the member's own",
            info="The sign-in happens in the member's usual browser, so an existing session at the "
            "identity provider is reused.",
            step=2,
        ),
        Node(
            "idp",
            "Identity provider",
            1400,
            560,
            w,
            h,
            icon="person",
            sub="any OIDC provider",
            info="Any standard OIDC provider: authorization code with PKCE for people (V3-D33). It "
            "redirects the browser with a code to the agent's loopback address; the agent then "
            "exchanges the code (and its PKCE verifier) for tokens here (dashed line).",
            step=2,
        ),
        Node(
            "keyring",
            "OS keyring",
            790,
            560,
            w,
            h,
            icon="key",
            sub="one entry per org and home",
            info="Access and refresh tokens, one entry per org URL and home: two homes sign in "
            "separately. Every process of the computer gets access tokens through the agent, never from here.",
            step=3,
        ),
        Node(
            "tools",
            "Native apps",
            180,
            560,
            w,
            h,
            icon="brush",
            sub="BrokerTokenSource",
            info="Processes the agent spawns get the agent's URL and a per-process secret, and ask "
            "GET /tokens/{org} for short-lived access tokens.",
            step=4,
        ),
    ]
    edges = [
        Edge("client", "agent", "POST /signin"),
        Edge("agent", "browser", "PKCE, code back", step=2, both=True),
        Edge("browser", "idp", "member signs in", step=2),
        Edge("agent", "idp", "", step=3, dashed=True),
        Edge("agent", "keyring", "tokens", step=3),
        Edge("tools", "agent", "GET /tokens/{org}", step=4),
    ]
    diagram(s, nodes, edges)
    s.text(
        "One sign-in serves the client and the native apps of that org. A refused refresh ends the "
        "session: the client shows **Sign in** again.",
        200,
        800,
        1520,
        size=28,
        align="center",
        markdown=True,
        step=5,
    )


SIGNIN_NOTES = """
**How it is used.** When a member is not signed in to an org, its client shows "You are not
signed in" with **Sign in** and **Retry**. Sign in opens the system browser at the org's identity
provider, **once for every TGZR client and tool of that org** on the computer. From a terminal:
`tgzr signin --org <url>` and `tgzr signout --org <url>`.

**How it works.**

1. The client asks the agent (`POST /signin`); it never sees a password or a refresh token.
2. The agent reads the org's public `/info` (its OIDC issuer, client id and scopes), discovers
   the provider, and runs the **authorization code flow with PKCE** (RFC 7636) with a **loopback
   redirect** on `127.0.0.1` and a random port (RFC 8252), in the system browser.
3. The code comes back to the agent, which exchanges it and stores the tokens in the **OS
   keyring**, one entry per org URL and home (two homes of one user sign in separately).
4. Every process gets short-lived access tokens from `GET /tokens/{org}`: the client, and the
   native apps the agent spawns (`BrokerTokenSource` in `tgzr.edge.agent.client`).

**What an identity provider must offer** (V3-D33): authorization code with PKCE for people.
TGZR requires no particular product. Machines (reactors, reactor hosts) never sign in this
way: they use credentials issued by the org (V3-D55, later chapters).
"""

# -- 10. the token broker ---------------------------------------------------------------------


def broker(s: SlideContext) -> None:
    concept(
        s,
        "The token broker",
        subtitle="One owner of the refresh tokens per computer (V3-D14)",
        used=[
            "One sign-in per org serves the client and native apps",
            "`tgzr signin --org <url>`, `tgzr signout --org <url>`",
            "Session expired: the client shows **Sign in** and **Retry**",
            "The org out of reach is not a sign-out: tokens are kept",
        ],
        built=[
            "Only the agent refreshes: other processes ask it",
            "Refresh under one lock per org, across processes",
            "Access tokens cached in memory, handed out short-lived",
            "A refused refresh (4xx) deletes the tokens: sign in again",
            "The org refused a token: `POST /tokens/invalidate`",
        ],
        dev=[
            "`app.context.session` gets its tokens from the broker",
            "Spawned processes: `BrokerTokenSource`",
            "Native apps: `current.session` (`tgzr.orgs.connect.script`)",
            "Reactors and reactor hosts: credentials issued by the org",
        ],
    )


BROKER_NOTES = """
**Why a broker** (V3-D14). Refresh tokens are often single-use: when two processes refresh the
same token at the same moment, one of them loses the session. The keyring entry is shared across
processes but a lock is not, so the **agent alone owns the refresh tokens**.

**How it is built** (`tgzr.edge.agent.broker.TokenBroker`). Access tokens are cached in memory per
org. When one expires, the broker takes **one lock per org that holds across processes**: a thread
lock, then a file lock in `<home>/agent/locks`. Whoever gets the lock second reloads the keyring
entry and finds the token the first one stored, so two processes asking together cause **one**
refresh. When the org refuses a token, `POST /tokens/invalidate` makes the next call refresh,
unless another process already stored a newer one.

**When a session expires.** The identity provider refusing the refresh token (a 4xx: expired,
revoked, rotated) ends the session: the broker deletes the dead tokens and answers "the session
expired: sign in again", and the client shows its **Sign in** page instead of failing every call.
The provider out of reach (a network error or a 5xx) leaves the tokens alone: it is not a sign-out.

**For developers.** In a NiceApp, `app.context.session` is an `OrgSession` fed by the broker:
never refresh tokens yourself. A process the agent spawns uses `BrokerTokenSource`; code inside a
native app reads `current.session` from `tgzr.orgs.connect.script` (V3-D54).
"""

# -- 11. the local agent ----------------------------------------------------------------------

AGENT_API = """
GET  /health
GET  /tokens/{org}          a short-lived access token
POST /signin  POST /signout
POST /environments/ensure   build a lock hash, once
GET  /environments          the store, sizes, use
POST /spawn  GET /processes/{id}
GET  /clients               orgs, states, badges
POST /clients/{org}/start   and /stop
GET  /clients/events        to the desktop
POST /desktop/open          a second tgzr hands over
"""


def agent(s: SlideContext) -> None:
    split(
        s,
        "The local agent",
        [
            "One per user and computer, started on demand (`tgzr agent`)",
            "HTTP on 127.0.0.1; `agent/instance.json` gives its port",
            "Callers prove who they are: a per-process secret, or the user's secret in the keyring",
            "Token broker, environment store, runs in an entity's context, org clients",
            "Logs: `<home>/agent/logs/agent.log`",
        ],
        AGENT_API,
        lang="text",
        caption="its local API (a selection)",
        size=26,
        left_w=640,
        code_size=24,
    )


AGENT_NOTES = """
**How it is used.** Members never start the agent: the desktop starts it on demand, and every
command (`tgzr envs`, `tgzr signin`...) talks to it. `tgzr --headless` runs the agent alone, for
servers. The desktop's Manage view, Agent tab, shows
its version and status.

**How it is built.** `tgzr.edge.agent` is one process per user and computer, an HTTP service on
`127.0.0.1` behind `tgzr.libs.localserver`'s guard. `<home>/agent/instance.json` holds only its
port and pid. Callers authenticate with a **per-process secret** (`TGZR_AGENT_SECRET`, given to
the processes it spawns) or the **per-user secret** in the keyring; a client process may only
act for its own org. It does four jobs:

- the **token broker** (previous slide);
- the **environment store**: environments by lock hash (V3-D20), built once under a file lock,
  never modified, garbage-collected (`tgzr envs list|gc|pin|unpin`);
- **runs in context**: `POST /spawn` starts a process (a native app) in an entity's context, as its
  caller decided, with `TGZR_*` variables; every run has a folder `<home>/agent/runs/<id>`;
- the **org clients**: start, warm, stop, badges, and the Host requests clients send to the window.

Native apps (V3-D61) build their own environments and start through `/spawn`; the
`tgzr-native-apps` skill has the details.
"""

# -- 12. developer mode -----------------------------------------------------------------------

DEV_COMMANDS = """
# in a tgzr.core checkout: every package editable in .venv
uv sync --all-packages
uv run tgzr --dev-repo . --reload

# your own NiceApp, on a development home
tgzr --home-dir ~/tgzr_home_dev \\
     --org https://org.example.com --reload --dev-repo .

# the org clients in browser tabs instead of the window
tgzr --web --reload --dev-repo .
"""


def dev_mode(s: SlideContext) -> None:
    split(
        s,
        "Developer mode",
        [
            "`--dev-repo <path>`: the clients run that repository's `.venv`",
            "Its lock hash is `dev`: Updates never replace it",
            "`--reload`: a client restarts when its Python code changes",
            "`--web`: the org clients in browser tabs",
            "`--home-dir`: a development home, apart from the daily one",
            "One agent per home: a running agent is reused; stop it first",
        ],
        DEV_COMMANDS,
        lang="bash",
        caption="developing with a real desktop",
        size=26,
        left_w=640,
        code_size=22,
    )


DEV_NOTES = """
**How it is used.** To see code in a real desktop, run TGZR on a **development home**
(`--home-dir`, or `TGZR_HOME`) with `--dev-repo <path>`: the org clients then run the
repository's own `.venv` (in the tgzr.core checkout, `uv sync --all-packages` installs every
package editable there). `--reload` restarts a client when one of its Python files changes and the
open page reconnects; the window title and the Manage header say "reload mode". `--web` shows the
org clients in browser tabs, marked as shown so they are never stopped as idle.

**How it is built.** With `--dev-repo`, the agent uses the repository's interpreter as the UI
environment and records its lock hash as `dev`, so the Updates page never offers to replace it.
Package changes from the hub or Manage > Packages are saved, but apply only when TGZR runs without
`--dev-repo`. The agent runs one client per org: if an org's client was already running without
`--reload`, TGZR warns; stop it from Manage or restart the agent.

**Traps.** `tgzr` attaches to an agent already running for the same home, whatever its version:
check which agent runs before blaming the code. A client keeps its `current` environment until it
is restarted into the `pending` one.

**For app developers** outside tgzr.core, the `tgzr-getting-started` and `tgzr-nice-app` skills
give the same loop for one project: tests with `uv run pytest`, then a development home.
"""

SLIDES = [
    Slide(title="Chapter 1: Getting TGZR", render=divider, steps=2, notes=DIVIDER_NOTES),
    Slide(title="The desktop side", render=desktop_map, steps=4, notes=MAP_NOTES),
    Slide(title="The tgzr executable", render=executable, steps=3, notes=EXECUTABLE_NOTES),
    Slide(title="What updates, and how", render=updates, steps=3, notes=UPDATES_NOTES),
    Slide(title="The home folder", render=home_folder, steps=2, notes=HOME_NOTES),
    Slide(title="The desktop window", render=desktop_window, steps=3, notes=WINDOW_NOTES),
    Slide(title="One client process per org", render=clients, steps=3, notes=CLIENTS_NOTES),
    Slide(title="Adding an org", render=adding, steps=3, notes=ADDING_NOTES),
    Slide(title="Signing in", render=signing_in, steps=5, notes=SIGNIN_NOTES),
    Slide(title="The token broker", render=broker, steps=3, notes=BROKER_NOTES),
    Slide(title="The local agent", render=agent, steps=2, notes=AGENT_NOTES),
    Slide(title="Developer mode", render=dev_mode, steps=2, notes=DEV_NOTES),
]

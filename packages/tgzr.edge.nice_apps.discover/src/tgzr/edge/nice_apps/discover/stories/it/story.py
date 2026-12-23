"""TGZR for IT: little to run, nothing to hand-install, privacy built in.

What it says: free to use on the TGZR cloud, or one small service per organization;
one sign-in; workstations set up by the platform; administration from a web page;
control over what machines install; personal data that can really be erased.
"""

from __future__ import annotations

from pathlib import Path

from ...deck import Slide, SlideContext, Story
from ..kit import cover, journey, listing, tagline, try_it, versus, window_with_panel


def welcome(s: SlideContext) -> None:
    cover(s, "TGZR for IT", "Simple to run. Safe by design.", [".shield", "server", "key"])


def run(s: SlideContext) -> None:
    s.title("Little to run")
    s.symbol("cloud", 200, 280, 300)
    s.text("Completely free to use on our cloud:", 560, 290, 1200, size=38, classes="font-bold")
    s.text("nothing to install on a server.", 560, 345, 1200, size=38)
    s.symbol("server", 260, 560, 180, step=2)
    listing(
        s,
        [
            ("app", "Or one small service per organization, one Docker image"),
            ("folder", "SQLite by default, PostgreSQL when you grow"),
            ("laptop", "1 CPU and 1 GB of RAM for a small team"),
        ],
        x=560,
        y=530,
        w=1200,
        size=30,
        first_step=2,
        gap=90,
    )


def sign_in(s: SlideContext) -> None:
    s.title("One sign-in")
    journey(
        s,
        [
            ("person", "People sign in once (OIDC)"),
            ("key", "Tokens kept in the system keyring"),
            ("server", "Machines get their own credentials"),
        ],
    )
    tagline(s, "TGZR never sees a password. Remove someone: their access ends at once.", step=4)


def workstations(s: SlideContext) -> None:
    s.title("Workstations, set up by the platform")
    journey(
        s,
        [
            ("download", "Double-click install"),
            ("tree", "Environments built from what the work needs"),
            ("laptop", "Updates built in the background"),
            ("check", "A failed build? The previous one stays"),
        ],
    )
    tagline(s, "No image to maintain, no tool to install by hand on each computer.", step=5)


def admin(s: SlideContext) -> None:
    s.title("Administered from a web page")
    window_with_panel(
        s,
        "Organization admin",
        ".shield",
        "Admin",
        [("group", "Members and groups"), ("puzzle", "Modules, with rollback"), ("chart", "Health")],
    )
    tagline(s, "Upgrades roll back by themselves when something fails. Backups while it runs.", step=3)


def control(s: SlideContext) -> None:
    s.title("Control and privacy")
    listing(
        s,
        [
            ("lock", "Choose which package sources computers may install from"),
            ("history", "Every change recorded: who, what and when"),
            ("key", "Personal data encrypted per person: erase someone for real"),
            ("chart", "OpenTelemetry, metrics and health checks, when you want them"),
        ],
        x=260,
        y=250,
        w=1400,
        gap=130,
    )


def compare(s: SlideContext) -> None:
    s.title("What changes for you")
    versus(
        s,
        [
            ("A server per tool", "Free on our cloud, or one small service"),
            ("Accounts everywhere", "One sign-in"),
            ("Tools installed by hand", "Environments built by the platform"),
            ("Erasing someone's data?", "Destroy their key: done"),
        ],
    )


def end(s: SlideContext) -> None:
    try_it(s, "Less to run, more to trust")


STORY = Story(
    id="it",
    title="TGZR for IT",
    tagline="Little to run, nothing to hand-install, privacy built in",
    audience=["IT", "system administrators"],
    minutes=4,
    symbols_dir=Path(__file__).parent / "symbols",
    slides=[
        Slide(
            title="TGZR for IT",
            render=welcome,
            steps=2,
            notes="For the people who keep the computers and the servers running, and the data safe.",
        ),
        Slide(
            title="Little to run",
            render=run,
            steps=4,
            notes="TGZR is completely free to use on our cloud. An organization can also run on its own server: "
            "one Python service, one Docker image (documented for CapRover), SQLite by default or PostgreSQL. "
            "1 CPU and 1 GB of RAM is enough for a small team.",
        ),
        Slide(
            title="One sign-in",
            render=sign_in,
            steps=4,
            notes="People sign in with OpenID Connect: TGZR never sees passwords. On each computer one broker "
            "keeps the tokens in the system keyring. Machines and services use their own client credentials.",
        ),
        Slide(
            title="Workstations, set up by the platform",
            render=workstations,
            steps=5,
            notes="One executable, double-click. Environments are built from the requirements the work declares, "
            "in the background, and switched on restart; a failed build keeps the previous one.",
        ),
        Slide(
            title="Administered from a web page",
            render=admin,
            steps=3,
            notes="Members and groups, modules (install, upgrade, uninstall, with automatic rollback), background "
            "processing status. Backups can run while the organization is live.",
        ),
        Slide(
            title="Control and privacy",
            render=control,
            steps=4,
            notes="The managing organization decides which package indexes its members' computers may install "
            "from. Personal data is encrypted per person; erasing a person destroys their key (crypto-shredding). "
            "Telemetry is off until you configure an endpoint.",
        ),
        Slide(title="What changes for you", render=compare, steps=4, notes="Before and after."),
        Slide(title="Less to run, more to trust", render=end, notes="tgzr.org: sign up, download."),
    ],
)

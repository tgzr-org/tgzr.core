"""Chapter 9 of the Tech Deep Dive: going further.

Agent skills shipped inside packages, starting a package of your own, the develop, test and
run loop, and where to read more. The deck's closing slide follows.
"""

from __future__ import annotations

from ...deck import Slide, SlideContext
from ..kit import tagline
from .dkit import Edge, Node, chapter, concept, diagram, points, split


def divider(s: SlideContext) -> None:
    chapter(
        s,
        9,
        "Going further",
        "Skills for your coding agent, your first package, and where to read more.",
        ["agent skills", "kinds of packages", "a uv project", "develop, test, run", "where to read more"],
    )


NOTES_DIVIDER = """
The last chapter turns from how TGZR works to how you start building on it.

- **Agent skills**: every tgzr package ships the instructions a coding agent needs to use it,
  and one command copies them into your project, matched to the versions you installed.
- **Your first package**: an org module, a reactor or a NiceApp, each a normal uv project that
  depends on the published platform packages.
- **The loop**: develop and test in your project, run it for real in a development home or on a
  local org, then publish it and let an org use it.
- **Where to read more**: the skills themselves, the reference packages, and tgzr.org.

None of this needs the `tgzr.core` repository: third-party developers work in their own
projects. The monorepo is only for the platform's maintainers.
"""


# -- agent skills ----------------------------------------------------------------------------


def skills_concept(s: SlideContext) -> None:
    concept(
        s,
        "Agent skills in every package",
        subtitle="The documentation your coding agent reads, at the version you installed",
        used=[
            "Your coding agent knows TGZR: skills in `.claude/skills`",
            "`skills init`, once per machine: how to start",
            "`skills sync` in a project, after each `uv sync`",
            "The skills match the installed versions",
            "Commit the synced folders with `uv.lock`",
        ],
        built=[
            "A package ships an `agent_skills` Python package",
            "Declared under the `tgzr.agent_skills` entry point",
            "One folder per skill, with its `SKILL.md`",
            "A manifest per folder: `.tgzr-skills.json`",
            "Sync never overwrites a skill edited by hand",
        ],
        dev=[
            "`uv run tgzr.tools.devops skills sync`",
            "`tgzr.tools.devops skills list`",
            "`tgzr.tools.devops skills check`",
            "Ship skills for your own packages the same way",
        ],
    )


NOTES_SKILLS = """
**What a skill is.** A folder with a `SKILL.md`: YAML front matter (`name`, `description`) and
markdown instructions, in the Agent Skills format that coding agents load when a task matches the
description. The platform's skills cover the vocabulary (`tgzr-overview`), starting a package
(`tgzr-getting-started`), each kind of package (`tgzr-org-module`, `tgzr-org-reactor`,
`tgzr-nice-app`), packaging and releases, environments, entities and access, farm jobs and DCC
plugins.

**Shipped inside the packages.** A skill lives next to the code it documents: `tgzr.orgs.org`
ships `tgzr-org-module`, `tgzr.edge.nice_client` ships `tgzr-nice-app`. Each package declares its
skills package under the `tgzr.agent_skills` entry point group. So the skills in a project always
describe the versions installed in it, and the package's tests check them.

**`tgzr.tools.devops skills`.** `init` installs the getting-started skill for your user, before
any project exists. `sync`, run in a project after `uv sync`, copies the skills of every installed
package into `.claude/skills` and `.agents/skills`, and writes a manifest `.tgzr-skills.json`
listing each skill with its distribution, version and content digest. A later sync replaces only
the skills it wrote, removes those whose package is gone, and refuses to overwrite a skill edited
by hand. `list` and `check` show and validate them.

Your own packages can ship skills the same way, for the people who build on them.
"""


# -- your first package ----------------------------------------------------------------------


def first_package(s: SlideContext) -> None:
    split(
        s,
        "Your first package",
        [
            "**Org module**: data, rules, commands, queries, in the org",
            "**Reactor**: automation outside the org, as a service",
            "**NiceApp**: pages and widgets in the desktop client",
            "A normal uv project, named after your organization",
            "The TGZR package index, then the platform packages",
            "Ranges on the platform: `>=0.3NN,<0.400`",
        ],
        """
uv init --lib --name acme.tickets acme-tickets
cd acme-tickets
# add the TGZR package index to pyproject.toml first
uv add tgzr.orgs.contract                # an org module's contract
uv add --optional org tgzr.orgs.org      # its server side, [org]
uv add --dev tgzr.tools.devops pytest
uv run tgzr.tools.devops skills sync     # the skills, for your agent
uv run pytest
""",
        lang="bash",
        caption="An org module, from nothing",
        size=26,
        left_w=620,
    )


NOTES_FIRST_PACKAGE = """
**Three kinds of package.** An **org module** adds data, rules, commands, queries, projections
and reactions to an org; it runs inside the org process and is installed by the org's operator. A
**reactor** automates or integrates from outside, as a service of the org with a credential the
org issues. A **NiceApp** adds pages, header items and widgets to the desktop client. A feature
often needs two: a module owns the data and rules, an app shows them, and the module tells the
desktops to install the app (`edge_requirements`).

**The project.** Each is a normal Python package built with hatchling and managed with uv. Name it
after your organization (`acme.tickets`): the `tgzr.` prefix belongs to the platform. Add the
TGZR package index to `pyproject.toml` (`[[tool.uv.index]]`) before adding tgzr packages, which
are not on PyPI. Then the dependencies of your kind: `tgzr.orgs.contract` plus `tgzr.orgs.org` in
the `[org]` extra for a module, `tgzr.orgs.reactors.sdk` for a reactor, `tgzr.edge.nice_client`
as a dev dependency for a NiceApp (the client provides it at runtime).

**Versions.** All platform packages share one version, and V3 releases are `0.3xx`: give each
tgzr dependency an upper bound on the next series (`>=0.302,<0.400`). Your package has its own
version, from your own git tags.

Then `skills sync`, and ask your agent to read the skill for your kind of package.
"""


# -- the loop --------------------------------------------------------------------------------


def loop(s: SlideContext) -> None:
    s.title("Develop, test, run, publish")
    nodes = [
        Node(
            "code",
            "Develop",
            160,
            280,
            360,
            120,
            icon="code",
            sub="your uv project",
            info="Your code, your tests, your dev dependencies and the synced skills, in your own "
            "repository. Reference packages to copy: tgzr.orgs.modules.tasks, "
            "tgzr.orgs.reactors.example, tgzr.edge.nice_apps.example.",
        ),
        Node(
            "test",
            "Test",
            780,
            280,
            360,
            120,
            icon="check",
            sub="uv run pytest",
            info="Each kind's skill shows how to test without a running org or client. A module's "
            "contract must import without the org: tgzr.tools.devops module check.",
        ),
        Node(
            "run",
            "Run for real",
            1400,
            280,
            360,
            120,
            icon="laptop",
            sub="a development home",
            step=2,
            info="A NiceApp: tgzr --home-dir ~/tgzr_home_dev --org <url> --web --dev-repo . "
            "A module: a local org of your own (tgzr.orgs.org init, modules install <folder>). "
            "A reactor: uv run <your script> with a service credential.",
        ),
        Node(
            "publish",
            "Publish",
            1400,
            640,
            360,
            120,
            icon="gift",
            sub="tag, build, upload",
            step=3,
            info="A git tag gives the version (hatch-vcs). Build the wheel, upload it to your "
            "package index, then push the tag. A module also commits its event schemas.",
        ),
        Node(
            "org",
            "An org trusts you",
            780,
            640,
            360,
            120,
            icon="building",
            sub="trusted publisher",
            step=3,
            info="An org installs modules only from trusted publishers, each tied to one package "
            "index. Its operator installs your module; reactors run as its services.",
        ),
        Node(
            "members",
            "Members use it",
            160,
            640,
            360,
            120,
            icon="group",
            sub="edge_requirements, hub",
            step=3,
            info="A module's edge_requirements tell the desktops to install its apps; the Hub app "
            "lists packages that ship tgzr_hub_data.toml.",
        ),
    ]
    edges = [
        Edge("code", "test", "change"),
        Edge("test", "run", "green", step=2),
        Edge("run", "publish", "ready", step=3),
        Edge("publish", "org", "index", step=3),
        Edge("org", "members", "install", step=3),
    ]
    diagram(s, nodes, edges)


NOTES_LOOP = """
**Two places, each with its own job.** Your project holds the code and runs the tests
(`uv run pytest`); each kind's skill shows how to test without a running org or client. A **tgzr
home** runs your package for real. Use a home of its own for development (`--home-dir
~/tgzr_home_dev` or `TGZR_HOME`), not your daily one: a home has one client per org, so a broken
checkout would break the client you use every day.

- **NiceApp**: `tgzr --home-dir ~/tgzr_home_dev --org <url> --web --dev-repo .` runs a client
  with your checkout installed editable.
- **Org module**: create an org of your own (`tgzr.orgs.org init`), install the module from its
  folder (`tgzr.orgs.org modules install ../acme-tickets`), trust your publisher in its `.env`,
  and `tgzr.orgs.org run`. Restart the org to load code changes.
- **Reactor**: register it as a service on an org (`tgzr.orgs.org services create`), then
  `uv run <your script> check` and `run` from your project.

**Publishing.** Tag, build, upload to your package index, then push the tag. An org loads a module
only when its `publisher` is one of the org's trusted publishers and its package came from that
publisher's index. `edge_requirements` resolve only published apps, and the Hub lists packages
that ship a `tgzr_hub_data.toml` (`tgzr.tools.devops hub-data check` shows what it will show).
"""


# -- where to read more ----------------------------------------------------------------------


def read_more(s: SlideContext) -> None:
    s.title("Where to read more")
    points(
        s,
        [
            "**The skills**, after `skills sync`: `tgzr-overview`, `tgzr-getting-started`",
            "**The reference packages**, to copy: `tgzr.orgs.modules.tasks`, "
            "`tgzr.orgs.reactors.example`, `tgzr.edge.nice_apps.example`",
            "**The org's own description** of itself: `GET /modules` lists every module with its "
            "commands, queries, event types and permissions",
            "**This deck's notes** (key N): each slide's details",
            "**tgzr.org**: TGZR, its downloads and its news",
        ],
        x=200,
        y=230,
        w=1520,
        size=34,
        each_step=True,
    )
    tagline(s, "Now pick a kind of package, and build on TGZR.", step=6, y=860)


NOTES_READ_MORE = """
Where the details live, from the closest to your code to the widest view.

- **The skills.** After `uv run tgzr.tools.devops skills sync`, your project has every skill of
  the packages it installs, at their versions. `tgzr-overview` gives the vocabulary and the
  package map; `tgzr-getting-started` the first steps; then `tgzr-org-module`,
  `tgzr-org-reactor` or `tgzr-nice-app`, and `tgzr-packaging-release` before your first release.
- **The reference packages.** `tgzr.orgs.modules.tasks` is the template for a module (a contract,
  a server side, a projection and a reaction built on another module's events);
  `tgzr.orgs.reactors.example` for a reactor; `tgzr.edge.nice_apps.example` for a NiceApp.
- **A running org.** `GET /modules` lists every installed module with its commands, queries,
  pages, event types and permissions; `GET /schemas/<event_type>/v<N>` gives each event's
  schema.
- **This deck.** Every slide's notes carry the details the slide only names.
- **tgzr.org** is the home of TGZR.

The next slide says how to get TGZR.
"""


SLIDES = [
    Slide(title="Going further", render=divider, steps=2, notes=NOTES_DIVIDER),
    Slide(title="Agent skills in every package", render=skills_concept, steps=3, notes=NOTES_SKILLS),
    Slide(title="Your first package", render=first_package, steps=2, notes=NOTES_FIRST_PACKAGE),
    Slide(title="Develop, test, run, publish", render=loop, steps=3, notes=NOTES_LOOP),
    Slide(title="Where to read more", render=read_more, steps=6, notes=NOTES_READ_MORE),
]

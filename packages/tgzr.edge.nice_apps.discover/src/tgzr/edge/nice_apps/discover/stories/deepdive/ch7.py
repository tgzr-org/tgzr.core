"""Chapter 7 of the Tech Deep Dive: Environments and DCCs (specs on entities, locks
resolved by the org, the agent's environment store, Blender and its plugins)."""

from __future__ import annotations

from ...deck import Slide, SlideContext
from .dkit import Edge, Node, chapter, code, concept, diagram, points, split

# -- 1. divider -----------------------------------------------------------------------------


def divider(s: SlideContext) -> None:
    chapter(
        s,
        7,
        "Environments and DCCs",
        "Each entity says which packages it needs; the org locks them; the agent builds and runs them.",
        ["EnvSpec", "inheritance", "locks", "explain", "environment store", "tgzr run", "Blender", "plugins"],
    )


# -- 2. map ---------------------------------------------------------------------------------


def chapter_map(s: SlideContext) -> None:
    s.title("From a requirement to a running tool")
    diagram(
        s,
        [
            Node(
                "spec",
                "Specs",
                160,
                250,
                sub="on entities",
                icon="tree",
                info="One EnvSpec per entity and profile (python, dcc:blender, farm:<name>), folded from the org "
                "root down to the entity.",
            ),
            Node(
                "modules",
                "Modules",
                160,
                560,
                sub="contributions",
                icon="puzzle",
                info="An org module can add requirements to every environment it concerns, for example the dcc "
                "module adds tgzr.dcc.blender to every dcc:blender environment.",
            ),
            Node(
                "org",
                "Org resolves",
                820,
                250,
                sub="compile_lock",
                icon="server",
                accent=True,
                info="The org resolves the effective spec for a target (Python version, platform, bundled "
                "packages) with uv, against its trusted indexes.",
            ),
            Node(
                "lock",
                "Lock",
                1480,
                250,
                sub="lock hash",
                icon="lock",
                info="Immutable and content-addressed: the sha256 of the normalized lock text. Many entities "
                "share a few locks. GET /locks/{lock_hash} gives the text.",
            ),
            Node(
                "probe",
                "DCC probe",
                820,
                560,
                sub="target, bundled",
                icon="eye",
                step=2,
                info="The agent probes each DCC install once: DCC and Python versions, platform and the "
                "distributions it bundles. Farm hosts report theirs to the org (V3-D57).",
            ),
            Node(
                "agent",
                "Local agent",
                1480,
                560,
                sub="store",
                icon="laptop",
                step=2,
                info="One per OS user. Builds one environment per lock hash (a venv, or a --target folder for a "
                "DCC), reuses it, and removes unused ones.",
            ),
            Node(
                "run",
                "tgzr run",
                1480,
                830,
                sub="python profile",
                icon="code",
                step=3,
                info="A command, a REPL (tgzr python) or an entry point in an entity's context, with TGZR_ORG, "
                "TGZR_CONTEXT, TGZR_LOCK_HASH and the spec's env.",
            ),
            Node(
                "blender",
                "Blender",
                820,
                830,
                sub="plugins",
                icon="brush",
                step=3,
                info="Started with a bootstrap that puts the environment first on sys.path and loads the studio's "
                "plugins (BlenderPlugin) in the context of the entity.",
            ),
        ],
        [
            Edge("spec", "org", "fold"),
            Edge("modules", "org", "adds"),
            Edge("org", "lock", "resolved"),
            Edge("agent", "probe", "probes", step=2),
            Edge("probe", "org", "target", step=2),
            Edge("lock", "agent", "by hash", step=2),
            Edge("agent", "run", "spawns", step=3),
            Edge("agent", "blender", "launches", step=3),
        ],
    )


# -- 3. specs ---------------------------------------------------------------------------------


def specs(s: SlideContext) -> None:
    concept(
        s,
        "Environment specs",
        subtitle="Requirements live on the entity tree and are inherited (V3-D18)",
        used=[
            "A project adds the studio pipeline, a shot pins a tool",
            "A sequence enables a Blender plugin for its shots",
            "Children inherit; a task can override or remove",
            "Managers edit specs on their entities",
        ],
        built=[
            "One `EnvSpec` per (entity, profile)",
            "Profiles: `python`, `dcc:<name>`, `farm:<name>`",
            "`ops`: `ReqOp` add, override, constrain, remove",
            "`interpreter`: a Python, or a DCC range `~=5.3.0`",
            "`env` variables (None unsets), `indexes` subset",
        ],
        dev=[
            "`environments.Spec.set` / `Spec.clear`",
            "`environments:write` for managers, `:read` viewers",
            "`environments.specs` lists the specs",
            "Module: `Module(environment_requirements=fn)`",
            "`fn(ctx: EnvContext)`: pure and fast",
        ],
    )


# -- 4. the fold ------------------------------------------------------------------------------


def the_fold(s: SlideContext) -> None:
    s.title("Folding a spec down the tree")
    x, w, h, gap = 160, 640, 104, 24
    levels = [
        (
            "Modules",
            "add tgzr.dcc.blender",
            "Each module declaring environment_requirements is one 'add' level, the most general. A module's "
            "contribution can be removed lower down; explain then says so.",
        ),
        (
            "Org root",
            "add studio-pipeline>=2,<3",
            "The spec with entity_id None. Every project inherits it.",
        ),
        (
            "Project",
            "constrain numpy<2",
            "constrain intersects the version range but never adds the package; while it is absent it is "
            "passed to uv as a constraint.",
        ),
        (
            "Shot SH010",
            "add studio-fx==1.4",
            "add: added if absent; if already present the specifiers are intersected and the extras united.",
        ),
        (
            "Task",
            "override studio-pipeline==2.3",
            "override replaces the inherited specifier and extras. remove drops a package. interpreter and "
            "indexes: the closest level that sets them wins; env keys merge, the closest wins.",
        ),
    ]
    nodes = [
        Node(f"l{i}", label, x, 230 + i * (h + gap), w, h, sub=sub, info=info, step=1 + i)
        for i, (label, sub, info) in enumerate(levels)
    ]
    nodes += [
        Node(
            "effective",
            "Effective spec",
            940,
            742,
            320,
            sub="spec hash",
            icon="tree",
            step=6,
            accent=True,
            info="The normalized effective spec plus the target is hashed into the spec hash: equal effective "
            "specs share one lock, whatever entities they come from.",
        ),
        Node(
            "lock",
            "Lock",
            1440,
            420,
            320,
            sub="compile_lock",
            icon="lock",
            step=7,
            info="uv pip compile --generate-hashes for the target's Python version and platform, against the "
            "spec's trusted indexes. The lock hash is the sha256 of its normalized text.",
        ),
        Node(
            "explain",
            "Explain",
            1440,
            742,
            320,
            sub="why is it here?",
            icon="eye",
            step=7,
            info="For each package, the levels and modules that added, overrode, constrained or removed it, "
            "with the effect of each step (added, intersected, replaced, removed, ignored).",
        ),
    ]
    diagram(
        s,
        nodes,
        [
            Edge("l4", "effective", "fold", step=6),
            Edge("effective", "lock", "resolve", step=7),
            Edge("effective", "explain", "steps", step=7),
        ],
    )


# -- 5. a spec in code ---------------------------------------------------------------------------

SPEC = """
from tgzr.orgs.contract.builtins import environments as envs
from tgzr.orgs.contract.builtins.environments import EnvSpec, ReqOp

spec = EnvSpec(
    interpreter="~=5.3.0",  # dcc:blender: a Blender version range
    ops=[
        ReqOp(op="add", requirement="studio-blender-tools>=1"),
        ReqOp(op="constrain", requirement="numpy<2"),
    ],
    env={"STUDIO_MODE": "prod", "OLD_VAR": None},  # None: unset
)
session.command(
    envs.set_spec,
    envs.SetSpec(entity_id=shot_id, profile="dcc:blender", spec=spec),
)
"""

MODULE = """
from tgzr.orgs.org.modules import EnvContext, Module

def env_requirements(ctx: EnvContext) -> list[str]:
    if ctx.profile == "dcc:blender":
        return ["studio-blender-tools>=1"]
    return []

module = Module(
    namespace="studio", version="1.0.0", publisher="platform",
    environment_requirements=env_requirements,
)
"""


def spec_code(s: SlideContext) -> None:
    s.title("A spec, and a module's contribution")
    points(
        s,
        [
            "A spec on a shot, for the `dcc:blender` profile",
            "`interpreter` is a DCC range for `dcc:` profiles",
            "A module adds requirements to every context it concerns",
            "`EnvContext`: `profile`, `target`, `dcc_name`, `dcc_version`, `entity_type`, `entity_path`",
        ],
        x=160,
        y=230,
        w=520,
        size=26,
    )
    code(s, SPEC, 720, 210, 1040, step=2, size=18, caption="on a shot")
    code(s, MODULE, 720, 690, 1040, step=3, size=18, caption="in a module's server.py")


# -- 6. locks ----------------------------------------------------------------------------------


def locks(s: SlideContext) -> None:
    concept(
        s,
        "Locks resolved by the org",
        subtitle="Content-addressed, immutable and sticky (V3-D19)",
        used=[
            "Everyone on SH010 runs the same packages",
            "A farm job names its exact environment",
            "'Why is this package here?' has an answer",
            "New versions only when someone refreshes",
        ],
        built=[
            "`compile_lock`: `uv pip compile --generate-hashes`",
            "Per target: Python version and platform",
            "A DCC's bundled packages: constraints, not installed",
            "Ahead of time on `Spec.Changed` and entity moves",
            "Events `Lock.Resolved`, `Lock.Failed`, `Lock.Refreshed`",
        ],
        dev=[
            "Query `environments.context`: `lock_hash`, `explain`",
            "`GET /locks/{lock_hash}`: the lock text",
            "`environments.Lock.refresh` for a subtree",
            "Tests: a fake `org.environments.resolver`",
            "Real resolutions are marked `slow`, `network`",
        ],
    )


# -- 7. the agent -----------------------------------------------------------------------------


def agent(s: SlideContext) -> None:
    concept(
        s,
        "The agent's environment store",
        subtitle="Built once per lock hash, reused, collected (V3-D20)",
        used=[
            "`tgzr run --org URL --context SH010 -- cmd`",
            "`tgzr python`: a Python in the shot's context",
            "Offline: the last answer for that context",
            "`tgzr envs list`, `gc`, `pin`, `unpin`, `ensure`",
        ],
        built=[
            "`<home>/envs/<hash[:2]>/<lock hash>/`",
            "`venv/` or `site/`, `env.json` written last",
            "A file lock per hash: concurrent requests build once",
            "Indexes checked against the managing org (V3-D26)",
            "GC: kept 30 days, pinned or in use; 20 GB budget",
        ],
        dev=[
            "`from tgzr.orgs.connect.script import current`",
            "`current.entity`, `current.session`",
            "`current.lock_hash`, `current.profile`",
            "`tgzr run --entry pkg.module:function`",
            "`--lock HASH`: a farm job's environment",
        ],
    )


# -- 8. launching Blender ---------------------------------------------------------------------


def launching(s: SlideContext) -> None:
    s.title("Opening a shot in Blender")
    w = 250
    diagram(
        s,
        [
            Node(
                "desktop",
                "Desktop",
                160,
                250,
                w,
                sub="Context page",
                icon="window",
                info="The Context page offers Open in Blender (or the deep link tgzr://<org>/context/<id>?run=blender). "
                "The client asks the agent: app.context.agent.run(entity, 'dcc:blender', [file], dcc='blender').",
            ),
            Node(
                "find",
                "Find, probe",
                610,
                250,
                w,
                sub="installs",
                icon="eye",
                info="Standard install folders, Steam, the Windows Store and TGZR_DCC_BLENDER_PATHS. Each install is "
                "probed once (blender -b --factory-startup --python-expr ...); probes are cached per executable.",
            ),
            Node(
                "context",
                "Org context",
                1060,
                250,
                w,
                sub="context query",
                icon="server",
                info="With the probed target and bundled packages. The agent picks the highest Blender in the spec's "
                "interpreter range; none fits: 'SH010 needs Blender ~=5.3.0; installed: 5.2.1, 5.4.0'.",
            ),
            Node(
                "build",
                "Build",
                1510,
                250,
                w,
                sub="--target",
                icon="cube",
                info="Once per lock hash, with Blender's own Python. Bundled packages are constrained at their "
                "versions and never installed.",
            ),
            Node(
                "start",
                "Blender",
                1510,
                560,
                w,
                sub="bootstrap",
                icon="brush",
                step=2,
                accent=True,
                info="blender [file] --python <env>/tgzr_bootstrap.py with TGZR_ORG, TGZR_CONTEXT, TGZR_LOCK_HASH, "
                "TGZR_AGENT_URL, TGZR_AGENT_SECRET, TGZR_DCC_SITE and the spec's env. Nothing on PYTHONPATH.",
            ),
            Node(
                "plugins",
                "Plugins",
                1060,
                560,
                w,
                sub="TGZR menu",
                icon="puzzle",
                step=2,
                info="The bootstrap checks that Blender's Python matches the lock, imports tgzr.dcc.blender, builds "
                "the context and loads the tgzr.dcc.blender.plugins entry points. Refused plugins are listed with "
                "their reason.",
            ),
            Node(
                "other",
                "Another file",
                1510,
                830,
                w,
                sub="other lock",
                icon="folder",
                step=3,
                info="On save the add-on stamps the scene with tgzr_context (org, entity, lock hash). A file of the "
                "same lock hash opens normally, even for another entity.",
            ),
            Node(
                "relaunch",
                "Relaunch",
                1060,
                830,
                w,
                sub="in SH020",
                icon="arrow",
                step=3,
                info="The agent starts a new Blender in the file's context. 'Open anyway' is allowed and shown as a "
                "warning in the TGZR menu. In background mode the decision is returned, never shown.",
            ),
        ],
        [
            Edge("desktop", "find", "agent"),
            Edge("find", "context", "target"),
            Edge("context", "build", "lock"),
            Edge("build", "start", "", step=2),
            Edge("start", "plugins", "loads", step=2),
            Edge("start", "other", "open", step=3),
            Edge("other", "relaunch", "offers", step=3),
        ],
    )


# -- 9. DCCs ----------------------------------------------------------------------------------


def dccs(s: SlideContext) -> None:
    concept(
        s,
        "DCCs: launchers, probes and bundled packages",
        subtitle="A DCC's embedded Python is never changed; one context per process",
        used=[
            "The org adds `tgzr.dcc.blender` to `launchers`",
            "Open in Blender from a shot: its plugins, its versions",
            "Two Blender versions side by side, each its folder",
            "A file from another shot offers to relaunch",
            "Switch context... in the TGZR menu",
        ],
        built=[
            "`DccLauncher`: find installs, probe, launch recipe",
            "Probed in the `launchers` env: the agent reads JSON",
            "Probe: versions, platform, **bundled** packages",
            "Bundled: `==` constraints, removed from the lock",
            "Placeholder wheels: no index needed (V3-D57)",
            "Interpreters cannot unload: one lock hash each",
        ],
        dev=[
            "Entry point group `tgzr.launchers`",
            "`launch_argv(..., background=)`, `probe_argv`",
            "Package `tgzr.dcc.<name>`: `CONTEXT_CLASS`",
            "`PLUGIN_BASE`, `install(runtime)`, `refresh`",
            "Background: `is_background()`, `schedule`, `exit`",
        ],
    )


# -- 10. a Blender plugin -------------------------------------------------------------------------

PLUGIN = """
from tgzr.dcc.blender import BlenderContext, BlenderPlugin

class StudioTools(BlenderPlugin):
    name = "studio_tools"
    dcc_api = ">=1,<2"
    def register(self, ctx: BlenderContext) -> None:
        import bpy  # only inside Blender
        class STUDIO_OT_publish(bpy.types.Operator):
            bl_idname = "studio.publish"
            bl_label = "Publish"
            def execute(self, context):
                self.report({"INFO"}, f"Publish {ctx.entity.label}")
                return {"FINISHED"}

        ctx.register_class(STUDIO_OT_publish)  # undone on unregister
        ctx.menu("Publish", "studio.publish")  # in the TGZR menu
"""


def plugin(s: SlideContext) -> None:
    split(
        s,
        "A Blender plugin",
        [
            "A `BlenderPlugin` subclass, named by an entry point in `tgzr.dcc.blender.plugins`",
            "`ctx.session`: the org as the artist; `ctx.entity`, `ctx.lock_hash`",
            "A failing plugin is **refused** and listed; Blender keeps running",
            "Reaches a shot through its `dcc:blender` spec",
        ],
        PLUGIN,
        caption="studio/blender/tools.py",
        left_w=560,
        size=26,
        code_size=17,
    )


# -- 11. DccUI and entries ----------------------------------------------------------------------

ASK = """
from typing import Literal
from pydantic import BaseModel, Field
from tgzr.dcc.core.services import DccUI

class RenderForm(BaseModel):
    frames: int = Field(ge=1, le=500, title="Frames")
    quality: Literal["draft", "final"] = "draft"

class Tools(BlenderPlugin):
    name = "tools"
    requires = (DccUI,)

    def register(self, ctx):
        ui = ctx.service(DccUI)
        ui.ask(RenderForm, title="Render", values={"frames": 24},
               on_done=self.render)  # None when cancelled
"""


def dcc_ui(s: SlideContext) -> None:
    split(
        s,
        "Asking the artist: DccUI",
        [
            "`DccUI` and `WorkFiles`: services every integration provides (V3-D53)",
            "`ask` takes a callback: a Blender dialog cannot block",
            "Background mode: complete `values`, or `InputRequired`",
            "`notify`, `progress`: JSON lines without a window",
            "Batch: `tgzr run --background --entry pkg.mod:fn`",
        ],
        ASK,
        caption="a form from a pydantic model",
        left_w=560,
        size=26,
        code_size=18,
    )


SLIDES = [
    Slide(
        title="Environments and DCCs",
        render=divider,
        steps=2,
        notes="""
Every tool TGZR runs on a machine (a script, a headless job, a Blender session, the org client's own UI) runs
in an environment chosen by the **entity** being worked on. Three pieces make this work (V3-D18 to V3-D22):

1. **Specs** on entities, inherited down the tree, owned by the org's built-in `environments` module.
2. **Locks** the org resolves with uv for each target: immutable, content-addressed, sticky.
3. **The local agent** (`tgzr.edge.agent`), which builds one environment per lock hash and runs tools in it.

DCCs (Blender first) add a twist: they bring their own embedded Python and bundled packages, which must never
be touched. The agent probes them, the org resolves around what they bundle, and studio plugins load inside
them through a small bootstrap. This chapter follows a requirement from a spec on a shot to a plugin running
in Blender.
""",
    ),
    Slide(
        title="From a requirement to a running tool",
        render=chapter_map,
        steps=3,
        notes="""
Hover a box for its role.

- **Step 1, the org's side.** Specs on entities and the modules' contributions are folded into an effective
  spec. The org resolves it with `compile_lock` for a target and records the lock under its hash.
- **Step 2, the machine's side.** The local agent knows the machine: its Python, its platform and, for DCCs,
  what each install bundles (the probe). It asks the org for the entity's context with that target, gets a lock
  hash, fetches the lock by hash and builds it once.
- **Step 3, running.** `tgzr run` and `tgzr python` spawn processes in the environment with the context in
  their environment variables; for a DCC the agent launches it with a bootstrap that loads the studio's
  plugins.

The same mechanism serves the farm (chapter 6): a job carries a lock hash, and the node builds exactly that
environment.
""",
    ),
    Slide(
        title="Environment specs",
        render=specs,
        steps=3,
        notes="""
**A spec** is one `EnvSpec` per (entity, profile). Every field is optional:

- `interpreter`: a Python version (`3.12`) for `python` and `farm:` profiles, a DCC version range (`~=5.3.0`)
  for `dcc:` profiles.
- `ops`: a list of `ReqOp(op, requirement)` with PEP 508 requirements, applied in order. `remove` takes a bare
  name. URL requirements are refused: packages come from the org's trusted indexes.
- `env`: environment variables; `None` unsets an inherited one.
- `indexes`: a subset of the org's trusted indexes, or `None` to inherit.

**Profiles.** `python` for scripts and headless tools (a venv), `dcc:<name>` for DCC sessions (a `--target`
folder for the DCC's interpreter), `farm:<name>` for farm jobs. The org client's UI environment is built the
same way but is not a profile.

**Commands.** `environments.Spec.set` and `Spec.clear` with `entity_id` (None for the org root) and `profile`;
`environments:write` is bound to `manager` on the entity and `admin` on the org, `environments:read` to
`viewer`.

**Module contributions.** A module passes `environment_requirements=fn` to its `Module(...)`. The function gets
an `EnvContext` (`profile`, `target`, `dcc_name`, `dcc_version`, `entity_type`, `entity_path`) and returns
requirement strings. It runs on every resolution: keep it pure and fast.
""",
    ),
    Slide(
        title="Folding a spec down the tree",
        render=the_fold,
        steps=7,
        notes="""
The fold goes from the most general level to the most specific: **module contributions, the org root spec,
each ancestor from the project down, the entity's own spec**. Per package:

| Op | Effect |
|---|---|
| `add` | add if absent; if present, intersect the specifiers and unite the extras |
| `override` | replace the inherited specifier and extras |
| `constrain` | intersect, never add (a uv constraint while the package is absent) |
| `remove` | drop it, even a module's contribution |

`interpreter` and `indexes`: the closest level that sets them wins. `env`: keys merge, the closest wins.

The normalized effective spec plus the target is hashed into the **spec hash**. Equal effective specs share
one lock: a hundred shots that add nothing of their own share their sequence's lock.

The `environments.context` query also answers **explain**: for each package, every step that touched it, with
its level (`module:<ns>`, `org` or `entity:<id>`), a readable label, the operation, the requirement and the
effect (`added`, `intersected`, `replaced`, `constrained`, `removed`, `ignored`...). This is the "why is this
package here?" view, and the first thing to look at when an environment surprises someone.
""",
    ),
    Slide(
        title="A spec, and a module's contribution",
        render=spec_code,
        steps=3,
        notes="""
**The spec.** This sets the `dcc:blender` spec of a shot: Blender 5.3.x, the studio's Blender tools added, numpy
kept below 2 (a constraint: it is not added if nothing needs it), an environment variable set and an inherited
one unset. `envs.set_spec` is the `environments.Spec.set` command; `session` is any `OrgSession` with
`environments:write` on the shot (a manager). Children of the shot inherit the spec.

To enable a plugin that is off by default (`default_enabled = False`, like the reference
`tgzr.dcc.blender.example`), the spec names it in `env`: `TGZR_DCC_PLUGINS=example`, with
`tgzr.dcc.blender[example]` added to the requirements.

**The module.** A module that needs a package in some environments contributes it instead of asking every
project to add it. The `dcc` module does this: every `dcc:` environment gets `tgzr.dcc.blender`. A contribution
is the most general level of the fold, so a project can still `remove` it, and `explain` names the module.

Changing a spec emits `environments.Spec.Changed`; the org resolves the new locks ahead of time for the known
targets, so the next `tgzr run` on that shot does not wait.
""",
    ),
    Slide(
        title="Locks resolved by the org",
        render=locks,
        steps=3,
        notes="""
**Resolving.** The org calls `tgzr.libs.package_management.compile_lock`: `uv pip compile --generate-hashes`
for the target's Python version and platform, against the spec's trusted indexes. A DCC's **provided**
packages are pinned as constraints at their bundled versions and removed from the lock: they are never
installed. Since V3-D57 they are also passed to uv as metadata-only placeholder wheels (`--find-links` in a
temporary folder), so they resolve even when the index lacks those versions; a requirement the bundled version
does not meet fails with uv's reason.

**Hashes.** The lock's header records the spec hash, the target, the indexes, the provided packages and uv's
version. The **lock hash** is the sha256 of the normalized text without the spec-hash and uv-version lines, so
two specs resolving to the same packages share one environment.

**When.** Ahead of time for the known targets (the `env_targets` setting, plus targets agents asked for in the
last 30 days) on `Spec.Changed` and entity moves; on demand by the context query. Locks are **sticky**: a spec
keeps its lock until it changes or someone runs `environments.Lock.refresh` on a subtree, the only way to pick
up new package versions. Events: `Lock.Resolved` (with the text), `Lock.Failed` (uv's message, retried later),
`Lock.Refreshed`.

**Reading.** `environments.context` answers `spec_hash`, `lock_hash`, `lock_url`, `interpreter`, `env`, `indexes`
and `explain`; `GET /locks/{lock_hash}` returns the text to any authenticated caller.
""",
    ),
    Slide(
        title="The agent's environment store",
        render=agent,
        steps=3,
        notes="""
**The agent** is one process per OS user (`tgzr agent`, started on demand), listening on 127.0.0.1. Callers
authenticate with a per-process secret given at spawn, or the per-user secret in the keyring. It is also the
**token broker**: it owns the refresh tokens, so every tool gets short access tokens from it.

**The store.** `<home>/envs/<hash[:2]>/<lock_hash>/` holds `lock.txt`, `build.log`, `venv/` (python, farm) or
`site/` (a DCC's `--target` folder), and `env.json`, written last: an environment is usable only once it exists.
A file lock per hash makes concurrent requests build once. Environments are never modified after they are
built. Before a build, every index the lock names must be accepted by the machine's managing org, or approved
by the user on an unmanaged machine (V3-D26).

**Running.** `tgzr run --org <org> --context <entity> [--profile python] -- <argv>` asks the org for the
context, ensures the environment and spawns the command with `TGZR_ORG`, `TGZR_CONTEXT`, `TGZR_PROFILE`,
`TGZR_LOCK_HASH`, the agent's URL and secret, `traceparent` and the spec's `env`. Offline it uses the last answer
for that context, and says so. In the script, `tgzr.orgs.connect.script.current` gives the entity, a session
acting as the member, the lock hash and the profile (V3-D54). `--entry` calls a function instead of a command
(V3-D52); each run has a folder under `<home>/agent/runs/` with its output and result.

**GC.** `tgzr envs gc` keeps environments in use, pinned, used in the last 30 days or serving an org client's UI;
above 20 GB it removes the least recently used.
""",
    ),
    Slide(
        title="Opening a shot in Blender",
        render=launching,
        steps=3,
        notes="""
Hover the boxes for the details of each step.

1. The artist picks a context in the desktop and clicks **Open in Blender**. The client asks the local agent to
   run the `dcc:blender` profile for that entity.
2. The agent **finds** Blender installs and **probes** each one once (cached per executable and modification
   time): Blender and Python versions, platform, and the distributions Blender bundles.
3. It asks the org for `environments.context` with that target and the bundled set, and picks the highest
   Blender in the spec's version range.
4. It builds, once per lock hash, a `--target` package folder with Blender's own Python.
5. It starts Blender with `--python <env>/tgzr_bootstrap.py` and the context variables. The bootstrap (standard
   library only) puts the folder first on `sys.path`, stops with a message if Blender's Python does not match
   the lock, imports `tgzr.dcc.blender`, builds the context and loads the plugins.

**One context per process.** An embedded interpreter cannot unload what it imported, so a Blender process runs
in exactly one lock hash. On save the add-on writes the scene property `tgzr_context`. Opening a file of
another lock hash offers **Relaunch in SH020**; *Open anyway* is allowed and shown as a warning. *Switch
context...* in the TGZR menu does the same for another entity. Plugins must not keep state that assumes the
context can change.
""",
    ),
    Slide(
        title="DCCs: launchers, probes and bundled packages",
        render=dccs,
        steps=3,
        notes="""
**A DCC integration** is a launcher, an integration package and a plugin base class; nothing changes in the
org, the agent or the desktop executable to add one.

- The **launcher** (`DccLauncher` subclass in the `tgzr.launchers` entry point group; Blender's is
  `tgzr.dcc.blender.launcher:BlenderLauncher`) finds installs, gives the probe command and the launch
  command (honouring `background=`), turned into a **launch recipe** (data).
- **The org makes a DCC available (V3-D60)** by adding its package to the `launchers` environment profile,
  usually at the org root (a show may pin another version). The agent builds that environment like any other,
  runs `python -m tgzr.dcc.core.probe` in it and reads only the JSON catalog it writes (installs, probes,
  recipes): it never imports a launcher, and every command it runs comes from code the org resolved.
- The **integration package** `tgzr.dcc.<name>` defines `CONTEXT_CLASS`, `PLUGIN_BASE`, `install(runtime)`,
  `refresh(runtime)`, `uninstall(runtime)` (the menu and the save and load hooks), and for entry points
  `is_background()`, `schedule(fn)` and `exit(runtime, code)`. It also provides the default `WorkFiles` and
  `DccUI` services (V3-D53).

**Bundled packages.** Blender 5.3 bundles Python 3.13, numpy and a few other distributions. TGZR never installs
over them: they are `==` constraints during resolution and are removed from the lock. Since V3-D57 the org
passes them to uv as placeholder wheels (`name-version-py3-none-any.whl`, metadata only), so a `dcc:blender` lock
resolves even on an index that lacks Blender's exact versions.

**Farm hosts (V3-D57).** Enrolled hosts probe with the org root's `launchers` environment and report the
result to the org (`tgzr reactors report-dccs`), so the
org can resolve a `dcc:blender` lock for the farm without any DCC on the asking side (chapter 6). A node whose
DCC does not match the lock's `# target:` header refuses the job.
""",
    ),
    Slide(
        title="A Blender plugin",
        render=plugin,
        steps=2,
        notes="""
A plugin is a `BlenderPlugin` subclass named by an entry point:

```toml
[project.entry-points."tgzr.dcc.blender.plugins"]
studio_tools = "studio.blender.tools:StudioTools"
```

- Import `bpy` **inside** `register`: the agent and your tests import the plugin's package outside Blender.
- `ctx.register_class(cls)` and `ctx.menu(label, operator)` are undone automatically when the plugin
  unregisters; `ctx.add_cleanup(fn)` registers any other undo step.
- The context (`BlenderContext`) gives `ctx.session` (an `OrgSession` on the context's org, tokens from the
  agent's broker), `ctx.entity` (an `EntityRef`; `ctx.entity.label` is the path "PRJ / SQ01 / SH010"),
  `ctx.org`, `ctx.lock_hash`, `ctx.profile`, `ctx.warnings` and `ctx.settings(ref)` (a module's settings
  folded down the tree, V3-D49).
- Call the org only through **module contracts** (the module's base install, never its `[org]` extra), with
  idempotency keys for commands a retry could send twice.
- Use Blender's own UI: operators, panels, menus. No Qt in Blender.
- A plugin that fails to import, asks for another `dcc_api` or raises in `register` is **refused** and listed
  with its reason in the TGZR menu; Blender and the other plugins keep running.

The plugin reaches artists through the entity's `dcc:blender` spec: add the package to the project, sequence or
shot that needs it. The reference is `tgzr.dcc.blender.example` (tasks of the context, mark done, submit a
render job).
""",
    ),
    Slide(
        title="Asking the artist: DccUI",
        render=dcc_ui,
        steps=2,
        notes="""
Every integration provides two services at `DEFAULT` priority (V3-D53), so plugins never write `bpy` (or later
`maya.cmds`) code for common needs:

- **`WorkFiles`**: open (returns the relaunch decision for a file of another lock hash) and save (stamps the
  context) the current file. Naming, versions and storage paths are the studio's: it replaces `WorkFiles` at a
  higher priority to add them.
- **`DccUI`**: `notify`, `progress` and `ask`. `ask(Form, title=..., values=..., on_done=...)` shows a dialog
  generated from a pydantic model (bool, int, float with bounds as a range, str, Literal or Enum, Path; another
  type raises `UnsupportedField`). It takes a **callback** because a Blender dialog cannot block Python code;
  `on_done` gets the validated model, or `None` when cancelled.

**Background mode** never waits: `notify` and `progress` print one JSON line each (`TGZR_NOTIFY:`,
`TGZR_PROGRESS:`), `ask` calls `on_done` at once when `values` are complete and otherwise raises
`InputRequired` naming the missing fields.

**Entry points (V3-D52).** `tgzr run --org ORG --context SH010 --profile dcc:blender --background --entry
studio_tools.batch:build_scene -- sh010.blend` runs a function in Blender after the plugins load, without the
window; the function gets a runtime (`session`, `entity`, `lock_hash`, `ctx`, `result_path`) and returns the
exit code. This is how farm jobs run in a DCC. In the `python` profile, `tgzr run --with-services` gives a
printing `HeadlessUI` as `DccUI`, so shared code runs there too.
""",
    ),
]

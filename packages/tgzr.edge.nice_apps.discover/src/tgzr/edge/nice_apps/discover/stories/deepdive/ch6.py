"""Chapter 6 of the Tech Deep Dive: Automation (reactors, service credentials, supervision,
dead letters)."""

from __future__ import annotations

from collections.abc import Sequence

from nicegui import ui

from ...deck import Slide, SlideContext
from ..kit import line
from .dkit import Edge, Node, chapter, concept, diagram, split


def _table(
    s: SlideContext,
    heads: tuple[str, str, str],
    rows: Sequence[tuple[str, str, str]],
    *,
    y: float = 230,
    row_h: float = 100,
) -> None:
    """A comparison: a header line, then one row (aspect, left, right) per step."""
    cols = ((160, 330), (510, 600), (1130, 630))
    for (x, w), head in zip(cols, heads, strict=True):
        s.text(head, x, y, w, size=32, classes="font-bold dd-col-head")
    for i, row in enumerate(rows):
        row_y = y + 80 + i * row_h
        for j, ((x, w), cell) in enumerate(zip(cols, row, strict=True)):
            with (
                s.box(x, row_y, w, row_h - 14, step=1 + i, interactive=False)
                .classes("tgzr-drawer relative rounded-borders flex items-center dd-points")
                .style(f"padding: 0 {s.size(20)}; font-size: {s.size(25)}")
            ):
                if j == 0:
                    line(s, cell, 26, "font-bold")
                else:
                    ui.markdown(cell)


# -- 1. divider -----------------------------------------------------------------------------


def divider(s: SlideContext) -> None:
    chapter(
        s,
        6,
        "Automation",
        "Processes that react to the org's events and call its commands, exactly once in effect.",
        ["reactors", "rules", "idempotency keys", "service credentials", "supervisors", "dead letters"],
    )


# -- 2. map -----------------------------------------------------------------------------------


def chapter_map(s: SlideContext) -> None:
    s.title("Automation at a glance")
    diagram(
        s,
        [
            Node(
                "org",
                "Org",
                820,
                230,
                sub="event log",
                icon="server",
                accent=True,
                info="The org keeps the event log and runs module commands. Everything on this slide talks to it "
                "through its public HTTP API, like the desktop does.",
            ),
            Node(
                "reactor",
                "Reactor",
                160,
                230,
                sub="reactors.sdk",
                icon="spark",
                step=2,
                info="An external process: it follows events over Server-Sent Events and calls commands with "
                "automatic idempotency keys. It authenticates as a service of the org (V3-D55).",
            ),
            Node(
                "host",
                "Reactor host",
                160,
                520,
                sub="tgzr reactors",
                icon="laptop",
                step=2,
                info="A machine enrolled by a person with org:self#reactor_host. Its supervisor starts the reactors "
                "declared 'lan', hands them short service tokens and restarts them.",
            ),
            Node(
                "jobs",
                "Jobs module",
                1440,
                230,
                sub="jobs.Job",
                icon="chart",
                step=3,
                info="tgzr.orgs.modules.jobs: a farm-neutral record of each job (submit, start, progress, "
                "outputs, complete, fail, cancel), with attempt fencing and throttling.",
            ),
            Node(
                "farm",
                "Farm manager",
                1440,
                470,
                sub="Deadline",
                icon="cloud",
                step=3,
                info="Schedules the work. The tgzr.farm.deadline adapter submits a CommandLine job and its event "
                "plugin reports starts, completion and failures with the job's token.",
            ),
            Node(
                "node",
                "Farm node",
                1440,
                760,
                sub="tgzr run",
                icon="cube",
                step=3,
                info="Runs the job's entry point in the exact environment it was submitted with (its lock hash), "
                "acting for the submitter on that one job.",
            ),
            Node(
                "orch",
                "Orchestrator",
                820,
                470,
                sub="a reactor",
                icon="tree",
                step=4,
                info="A reactor following jobs.Job events and submitting the next jobs of a pipeline (V3-D56).",
            ),
            Node(
                "watchdog",
                "Watchdog",
                820,
                760,
                sub="jobs.watchdog",
                icon="eye",
                step=4,
                info="A service that fails running jobs with no sign of life for 600 seconds, reason 'lost: ...'.",
            ),
        ],
        [
            Edge("org", "reactor", "events / commands", step=2, both=True),
            Edge("host", "reactor", "starts, token", step=2),
            Edge("org", "jobs", "module", step=3, both=True),
            Edge("jobs", "farm", "submitted", step=3),
            Edge("farm", "node", "runs", step=3),
            Edge("orch", "org", "job events / submit", step=4, both=True),
            Edge("watchdog", "jobs", "fail lost jobs", step=4),
        ],
    )


# -- 3. reactors -----------------------------------------------------------------------------


def reactors(s: SlideContext) -> None:
    concept(
        s,
        "Reactors",
        subtitle="Automation that runs outside the org and calls it like any client",
        used=[
            "Glue between modules: a new person gets a task",
            "Studio-specific rules, without forking a module",
            "Integrations with external systems",
            "Bridges that mirror facts between two orgs",
        ],
        built=[
            "A process with a **service credential** (V3-D55)",
            "Follows `GET /events/stream` (Server-Sent Events)",
            "Checkpoint in `STATE_FILE`, never backwards",
            "Commands through `OrgSession`, keys added",
            "Retries, then **dead letters** per rule",
        ],
        dev=[
            "`tgzr.orgs.reactors.sdk`: `Reactor`, `Context`",
            "`@reactor.on(event_type, needs=[...])`",
            "`ctx.command(ref, payload)`, `ctx.query(...)`",
            "`raise Skip(...)` when there is nothing to do",
            "`reactor_main(...)`: `check`, `run`, `dead-letters`",
        ],
    )


# -- 4. a rule -------------------------------------------------------------------------------

RULE = """
reactor = Reactor("tgzr.orgs.reactors.example")
@reactor.on("directory.Person.Registered",
            needs=["directory:read", "entities:write",
                   "tasks:read", "tasks:write"])
def onboarding_task(ctx: Context[Settings], event: StoredEvent):
    person_id = event.stream_id
    ctx.query(tasks.board, tasks.BoardParams(assignee_id=person_id),
              min_position=event.position)  # read at the event
    task = entities.CreateEntity(
        type="task", code=f"onboard-{person_id[:8]}",
        name=ctx.settings.onboarding_title,  # formatted in the file
        parent_id=ctx.settings.onboarding_project)
    created = ctx.command(entities.create_entity, task)  # key added
    assign = tasks.AssignTask(person_id=person_id)
    ctx.command(tasks.assign_task, assign,
                aggregate_id=created.aggregate_id)
"""


def a_rule(s: SlideContext) -> None:
    split(
        s,
        "A reactor rule",
        [
            "A rule is a function for **one event type**",
            "`needs=` lists the permissions; `check` compares them with the service's",
            "Query at `min_position=event.position`: the projection has seen the event",
            "Two commands, two automatic keys: a replay creates nothing twice",
        ],
        RULE,
        caption="tgzr/orgs/reactors/example/rules.py (shortened)",
        left_w=500,
        size=26,
        code_size=17,
    )


# -- 5. the loop -----------------------------------------------------------------------------


def the_loop(s: SlideContext) -> None:
    s.title("Delivered at least once, applied once")
    diagram(
        s,
        [
            Node(
                "stream",
                "Event stream",
                160,
                250,
                sub="/events/stream",
                icon="arrow",
                info="Server-Sent Events, filtered to the rules' event types and to what the service may read. "
                "After a drop it reconnects with Last-Event-ID. A missing read permission is silence, not an error.",
            ),
            Node(
                "rule",
                "Rule",
                600,
                250,
                sub="@reactor.on",
                icon="spark",
                accent=True,
                info="Each rule handling the event type runs in turn. Fatal, 401, 403 or 'access revoked' stop the "
                "reactor: a person must fix the configuration.",
            ),
            Node(
                "checkpoint",
                "Checkpoint",
                1040,
                250,
                sub="STATE_FILE",
                icon="history",
                info="The last handled position, saved atomically once every rule is done with the event. It records "
                "the org's URL and refuses a file written for another org. START=head or beginning on a first run.",
            ),
            Node(
                "skip",
                "Skip",
                160,
                520,
                sub="raise Skip(...)",
                icon="check",
                step=2,
                info="Nothing to do (not a task, already assigned, a domain refusal): logged, and the event is done.",
            ),
            Node(
                "retry",
                "Retry",
                600,
                520,
                sub="1 s to 60 s",
                icon="history",
                step=2,
                info="Org unavailable (network, 429, 502-504, projection_lagging): retried until it works. Any other "
                "exception: retried MAX_ATTEMPTS times (default 5).",
            ),
            Node(
                "dead",
                "Dead letters",
                600,
                800,
                sub="DEAD_LETTER_FILE",
                icon="folder",
                step=2,
                info="After the last attempt the event is parked for that rule and the reactor moves on. "
                "'dead-letters list | retry | drop' handle them; a retry sends the same idempotency keys.",
            ),
            Node(
                "command",
                "Command",
                1040,
                520,
                sub="ctx.command",
                icon="code",
                step=3,
                info="Idempotency-Key = hash of (reactor name, rule name, event id, index of the call in the rule "
                "run). Same event, same commands in the same order: same keys.",
            ),
            Node(
                "orgnode",
                "Org",
                1480,
                520,
                sub="keys: 7 days",
                icon="server",
                step=3,
                info="A known key answers with the first result (result.replayed is true) instead of running the "
                "command again; the same key with another payload is refused (idempotency_key_reused).",
            ),
        ],
        [
            Edge("stream", "rule", "event"),
            Edge("rule", "checkpoint", "done"),
            Edge("rule", "skip", "nothing to do", step=2),
            Edge("rule", "retry", "error", step=2),
            Edge("retry", "dead", "5 attempts", step=2),
            Edge("rule", "command", "", step=3),
            Edge("command", "orgnode", "key", step=3),
        ],
    )


# -- 6. reaction or reactor ------------------------------------------------------------------


def reaction_or_reactor(s: SlideContext) -> None:
    s.title("Module reaction or reactor?")
    _table(
        s,
        ("", "Module reaction", "Reactor"),
        [
            ("Installed", "In the org, as a module", "Nowhere: a process with credentials"),
            ("Identity", "The module", "A **service** of the org"),
            ("Permissions", "Its own module's (`ns:*`)", "What the service's relations grant"),
            ("Delivery", "Exactly once", "At least once, keys make it once"),
            ("Reads", "Its own projections, directly", "Module queries over HTTP"),
            ("Good for", "The module's own invariants", "Glue, studio rules, integrations"),
        ],
        y=200,
        row_h=110,
    )


# -- 7. running a reactor ----------------------------------------------------------------------


def running(s: SlideContext) -> None:
    concept(
        s,
        "Running and supervising a reactor",
        subtitle="Credentials issued by the org (V3-D55): nothing to set up in the identity provider",
        used=[
            "An admin creates a **service** and grants it relations",
            "Its secret is shown **once**; `services rotate` replaces it",
            "`check`, then `run`: it says what is missing",
            "Removing the service stops the reactor at once",
        ],
        built=[
            "`POST /services/token`: short tokens signed by the org",
            "`reactors declare`: package, version, placement",
            "`org`: the supervisor next to the org mints tokens",
            "`lan`: an enrolled host, its credential in the keyring",
            "Heartbeats: version and events behind, every 30 s",
        ],
        dev=[
            "`TGZR_REACTOR_ORG_URL`, `_CLIENT_ID`, `_CLIENT_SECRET`",
            "`tgzr reactors enroll --org URL --name server-01`",
            "`tgzr reactors supervise --org URL`",
            "`tgzr.orgs.org reactors export --format systemd`",
            "Supervised: `TGZR_REACTOR_TOKEN_FILE`, no secret",
        ],
    )


SLIDES = [
    Slide(
        title="Automation",
        render=divider,
        steps=2,
        notes="""
This chapter covers how work happens **without a person clicking**: reactors, which react to what happens
on an org.

A **reactor** is an external process. It is installed nowhere: it authenticates to the org as a *service*,
follows the event log over Server-Sent Events and calls module commands through the public API, exactly like
the desktop does. The SDK (`tgzr.orgs.reactors.sdk`) gives the loop, the checkpoint, automatic idempotency keys,
retries and dead letters; you write rules.
""",
    ),
    Slide(
        title="Automation at a glance",
        render=chapter_map,
        steps=3,
        notes="""
Hover a box for its role.

- **Step 1, the org.** It owns the event log and runs module commands. Nothing in this chapter is a special
  channel: reactors use the org's public HTTP API, like the desktop.
- **Step 2, reactors.** A reactor reads `GET /events/stream` and calls `POST /commands`. It runs on a server of
  the studio, next to the org (`placement: org`) or on an enrolled machine (`placement: lan`), where
  `tgzr reactors supervise` starts it with a short service token and restarts it when it stops.
- **Step 3, around it.** The reactor's identity is a **service** of the org, with its own relations. A
  supervisor next to the org (`placement: org`) starts the reactors and mints their tokens. Events a rule keeps
  failing on are parked as **dead letters**, for a person to retry or drop.
""",
    ),
    Slide(
        title="Reactors",
        render=reactors,
        steps=3,
        notes="""
**Used for** anything that should happen *because* something happened, and does not belong to one module:
"a new person gets an onboarding task", "a task created without assignee goes to triage", a bridge to an
external tracker, a mirror between two orgs (`tgzr.orgs.reactors.sdk.bridge`).

**How it works.** At start, `run` calls `GET /me`: bad credentials stop it at once, and `ctx.actor` becomes the
service's actor. It subscribes to the event stream for exactly its rules' event types; the org also filters by
access, so a missing read permission means *silence*, which `check` detects. After each event, once every rule
is done, it saves the position in `STATE_FILE` atomically and never backwards. The org does not track
subscribers: the checkpoint is the reactor's.

**For developers.** A reactor package has `config.py` (a `ReactorSettings` subclass: every setting is also
`TGZR_REACTOR_<NAME>`), `rules.py` (a `Reactor("your.package")` and `@reactor.on(...)` functions) and `cli.py`
(`reactor_main(load_reactor, Settings, prog=...)`, which gives `check`, `run` and `dead-letters`). Declare a
`tgzr.orgs.reactors` entry point and hub data so the hub lists it (V3-D42). The reactor's name is part of
every idempotency key: keep it stable. Run one instance per service and state file.
""",
    ),
    Slide(
        title="A reactor rule",
        render=a_rule,
        steps=2,
        notes="""
The first rule of `tgzr.orgs.reactors.example`, shortened.

- `needs=` declares the permissions the rule uses. `check` compares them with what the service is granted and
  names what is missing, and lists event types no installed module emits.
- `min_position=event.position` is *read your writes*: projections follow the log asynchronously, so the org
  waits until the `tasks` projection has processed the log up to the event, or answers `projection_lagging`,
  which the loop retries.
- `entities.create_entity` is not idempotent by itself: it creates a new entity each time. But each
  `ctx.command` carries an `Idempotency-Key` derived from the reactor, the rule, the event id and the index of
  the call, so when the event comes back (a crash before the checkpoint, a lost response, a dead letter retried)
  the org answers with the first result (`created.replayed` is true) and the assignment goes to the same task.
- This works only if the rule sends **the same commands in the same order with the same payloads** for the
  same event: decide from the event and from queries at its position, never from the clock or random values.
  Here the task's code is derived from the person's id.
- Domain refusals (`ProblemCode.REJECTED`, `NOT_FOUND`) become `Skip`; the full file shows it.
""",
    ),
    Slide(
        title="Delivered at least once, applied once",
        render=the_loop,
        steps=3,
        notes="""
The loop the SDK runs for every event, and what each outcome does.

- **Returns**: next rule, next event; the checkpoint advances when every rule is done.
- **`Skip`**: nothing to do; logged. Catch `ProblemError` with a rejected code and raise `Skip` for domain
  refusals, so one bad event does not block the stream.
- **Org unavailable** (network error, 429, 502-504, `projection_lagging`): retried with backoff from 1 s up to
  60 s, *until it works*.
- **Any other exception**: retried `MAX_ATTEMPTS` times (default 5), then the event is **parked** for that rule
  in `DEAD_LETTER_FILE` with the error and the attempts, and the reactor moves on. Fix the cause, then
  `dead-letters retry` (all, or some event ids) or `dead-letters drop`.
- **`Fatal`, 401, 403, access revoked**: the reactor stops; a person must fix its configuration.

Delivery is *at least once*; idempotency keys make the effect *once*. The org keeps keys 7 days, so a full
replay of older events runs commands again: a rule that must survive that also looks before it creates.
A rule reacting to an event type its own commands emit should skip `event.actor == ctx.actor`, or it feeds
itself.
""",
    ),
    Slide(
        title="Module reaction or reactor?",
        render=reaction_or_reactor,
        steps=6,
        notes="""
Both react to events; they differ in where they run and what they may touch.

A **module reaction** (`@module.reaction("directory.Person.Archived")` in a module's `server.py`) runs inside
the org, in the module's process, exactly once per event, with the module's own permissions. It reads its own
projections directly. Use it for the module's **own invariants**: what must always follow from its own events
or from another module's events about things it owns. It ships with the module and is installed by the org's
operator.

A **reactor** is installed nowhere on the org: it is a process with a service credential, and the org treats
it like any other caller. It has only what its service's relations grant, reads through module queries over HTTP,
and receives events at least once (made once by idempotency keys). Use it for **glue between modules**,
**studio-specific rules** that should not be baked into a shared module, and **integrations** with systems
outside the org. A studio can write, deploy and change a reactor without asking the org's operator to install
code.

Rule of thumb: if the rule is part of what the module *means*, write a reaction; if it is a decision of one
studio or a bridge to something else, write a reactor.
""",
    ),
    Slide(
        title="Running and supervising a reactor",
        render=running,
        steps=3,
        notes="""
**Identity (V3-D55).** The identity provider knows people and the org's own clients only. A reactor is a
**service** of the org: `tgzr.orgs.org services create <name>` (or the admin UI's Services page) makes the
org issue a client id `tgzr-svc-...` and a secret shown once; the org keeps only its hash. An admin then
grants it relations, only what its rules need: `org:self#reactor@service:<client id>`, an entity relation
on the entities it works on. The reactor
exchanges it at `POST /services/token` for 15-minute tokens signed by the org (`ClientCredentials.for_org`).
`services rotate` makes the old secret stop working at once; removing the service ends the reactor's stream
with "access revoked".

**Running it yourself.** Put `TGZR_REACTOR_ORG_URL`, `TGZR_REACTOR_CLIENT_ID` and `TGZR_REACTOR_CLIENT_SECRET` in
a `chmod 600` `.env`, then `check` and `run`. `tgzr.orgs.org reactors export --format compose|systemd|winsw`
writes a service definition running `uvx --from <package>==<version> <script> run`.

**Supervised.** An admin declares the reactor (`tgzr.orgs.org reactors declare <name> --package ... --version
... --publisher ... --service ... --placement org|lan`). For `org`, `tgzr.orgs.org reactors supervise` runs next
to the org and mints the tokens. For `lan`, a person with `org:self#reactor_host` signs in on a machine and runs
`tgzr reactors enroll`; the host gets its own credential in the OS keyring, and `tgzr reactors supervise` starts
the reactors with a token file (`TGZR_REACTOR_TOKEN_FILE`), refreshes it, restarts them with a backoff and
follows new versions. No secret reaches a supervised reactor. With `TGZR_REACTOR_NAME` set, the SDK posts
heartbeats; `tgzr.orgs.org reactors list` shows each reactor's version, events behind, online or offline.
""",
    ),
]

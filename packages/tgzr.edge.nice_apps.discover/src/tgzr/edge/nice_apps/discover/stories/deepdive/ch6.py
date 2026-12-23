"""Chapter 6 of the Tech Deep Dive: Automation (reactors, farm jobs, orchestrators, the
Deadline adapter)."""

from __future__ import annotations

from collections.abc import Sequence

from nicegui import ui

from ...deck import Slide, SlideContext
from ..kit import line
from .dkit import Edge, Node, chapter, code, concept, diagram, points, split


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
        "Processes that react to the org's events, and jobs that run on a render farm.",
        ["reactors", "service credentials", "dead letters", "farm jobs", "job tokens", "orchestrators", "Deadline"],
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
            "`tgzr reactors enroll --org URL --name render-01`",
            "`tgzr reactors supervise --org URL`",
            "`tgzr.orgs.org reactors export --format systemd`",
            "Supervised: `TGZR_REACTOR_TOKEN_FILE`, no secret",
        ],
    )


# -- 8. farm jobs -----------------------------------------------------------------------------


def farm_jobs(s: SlideContext) -> None:
    concept(
        s,
        "Farm jobs",
        subtitle="A job is an entry point in a lock hash (V3-D52), recorded as events by the org",
        used=[
            "Submit a render from Blender, an app or a script",
            "Follow it anywhere: `jobs.list`, `jobs.get`, events",
            "A re-run uses the same environment",
            "Cancel from the org, whatever the farm",
        ],
        built=[
            "`tgzr.orgs.modules.jobs`: farm-neutral",
            "Attempt fencing: an older attempt is refused",
            "Throttled: one `Progressed` per 30 s, one `Alive` a minute",
            "**Job token** (V3-D33): signed by the org, one job",
            "Watchdog: no sign for 600 s means failed, 'lost'",
        ],
        dev=[
            "`jobs.submit_job` with `jobs.SubmitJob(...)`",
            "`jobs.job_token` for the farm node",
            "Node: `start_job`, `progress_job`, `heartbeat`",
            "`record_output`, `complete_job`, `fail_job`",
            "Keys `<job id>:<attempt>:<seq>`: retries apply once",
        ],
    )


# -- 9. a job's life ---------------------------------------------------------------------------


def job_life(s: SlideContext) -> None:
    s.title("A job's life")
    w, h = 250, 110
    diagram(
        s,
        [
            Node(
                "submitted",
                "Submitted",
                160,
                260,
                w,
                h,
                sub="submit_job",
                icon="download",
                info="jobs.Job.Submitted: entity, farm, job_type, profile, lock_hash, entry, params, submitted_by "
                "and caused_by. Checked with jobs:submit on the job's entity.",
            ),
            Node(
                "queued",
                "Queued",
                610,
                260,
                w,
                h,
                sub="farm id",
                icon="cloud",
                info="The farm adapter records the farm's own id (Deadline's job id) with record_external_id.",
            ),
            Node(
                "started",
                "Started",
                1060,
                260,
                w,
                h,
                sub="attempt, node",
                icon="spark",
                accent=True,
                info="jobs.Job.Started for each attempt, with its node. Commands carrying an older attempt are "
                "refused from now on: 'stale attempt 2 (current 3)'.",
            ),
            Node(
                "running",
                "Running",
                1510,
                260,
                w,
                h,
                sub="progress",
                icon="chart",
                info="progress {attempt, percent, message} and heartbeat {attempt}: accepted every time, kept at "
                "most once per 30 s (Progressed) and once a minute (Alive). record_output emits OutputProduced.",
            ),
            Node(
                "cancelled",
                "Cancelled",
                610,
                560,
                w,
                h,
                sub="cancel_job",
                icon="lock",
                step=2,
                info="jobs:cancel on the job's entity. A cancelled job never starts again.",
            ),
            Node(
                "failed",
                "Failed",
                1060,
                560,
                w,
                h,
                sub="reason",
                icon="bell",
                step=2,
                info="fail {attempt, reason, logs_ref}. A failed job may start again with a higher attempt: "
                "the farm's retry.",
            ),
            Node(
                "completed",
                "Completed",
                1510,
                560,
                w,
                h,
                sub="outputs",
                icon="check",
                step=2,
                info="complete {attempt, exit_code, outputs_ref, outputs}. Final: later commands are refused "
                "('job ... is completed').",
            ),
            Node(
                "watchdog",
                "Watchdog",
                1060,
                830,
                w,
                h,
                sub="600 s silent",
                icon="eye",
                step=3,
                info="python -m tgzr.orgs.modules.jobs.watchdog, a service with org:self#reactor. jobs.lost lists "
                "the jobs it would fail; a node coming back later is fenced out.",
            ),
        ],
        [
            Edge("submitted", "queued", "farm id"),
            Edge("queued", "started", "start"),
            Edge("started", "running", "progress"),
            Edge("queued", "cancelled", "cancel", step=2),
            Edge("running", "failed", "fail", step=2),
            Edge("running", "completed", "complete", step=2),
            Edge("failed", "started", "attempt + 1", step=2, dashed=True),
            Edge("watchdog", "failed", "lost", step=3),
        ],
    )


# -- 10. submitting ---------------------------------------------------------------------------

SUBMIT = """
from tgzr.orgs.connect import idempotency_key_for
from tgzr.orgs.modules.jobs import contract as jobs
result = ctx.session.command(  # in a BlenderPlugin
    jobs.submit_job,
    jobs.SubmitJob(
        entity_id=ctx.entity.id,
        farm="deadline",
        job_type="blender.render",
        profile="dcc:blender",
        lock_hash=ctx.lock_hash,  # the artist's exact environment
        entry="tgzr.dcc.blender.example:render",
        params={"file": blend_file, "frames": "1-100"},
    ),
    idempotency_key=idempotency_key_for("render", ctx.entity.id,
                                        blend_file),
)
"""


def submitting(s: SlideContext) -> None:
    split(
        s,
        "Submitting a job",
        [
            "From a Blender plugin: `ctx.lock_hash` is the session's environment",
            "`entry` runs on the node, in that lock: the node has the artist's plugins",
            "`params` is small JSON, **no personal data**: events cannot be erased",
            "Then `jobs.job_token` gives the submitter a token for the node",
        ],
        SUBMIT,
        caption="after tgzr.dcc.blender.example.submit_render",
        left_w=560,
        size=26,
        code_size=18,
    )


# -- 11. pipelines ----------------------------------------------------------------------------


def pipelines(s: SlideContext) -> None:
    s.title("Pipelines: jobs chained by orchestrators")
    s.text("V3-D56 and V3-D57", 160, 185, 1600, size=30, align="center", classes="opacity-70")
    diagram(
        s,
        [
            Node(
                "export",
                "Export job",
                160,
                270,
                sub="record_output",
                icon="cube",
                info="Each output as it is produced: record_output {attempt, key, data} emits jobs.Job.OutputProduced. "
                "data is a reference (16 KiB at most), not the data. 100 meshes: 100 next jobs, as it goes.",
            ),
            Node(
                "orch",
                "Orchestrator",
                820,
                270,
                sub="a reactor",
                icon="tree",
                accent=True,
                info="Follows jobs.Job events and decides the next steps from the results. Studios write their own; "
                "the export job knows nothing of the steps after it.",
            ),
            Node(
                "lock",
                "Farm lock",
                1480,
                270,
                sub="farm: true",
                icon="lock",
                step=2,
                info="An orchestrator has no DCC: it asks the org with farm=True, a dcc: profile and dcc_version. The "
                "org resolves with the probe an enrolled host reported and answers a lock_hash.",
            ),
            Node(
                "hosts",
                "Farm hosts",
                1480,
                640,
                sub="report-dccs",
                icon="laptop",
                step=2,
                info="Enrolled hosts report their DCC installs (version, Python target, bundled packages) at enroll, "
                "when their supervisor starts and with 'tgzr reactors report-dccs'. org.host_dccs lists them.",
            ),
            Node(
                "next",
                "Next job",
                820,
                640,
                sub="caused_by",
                icon="spark",
                step=3,
                info="submit_job with caused_by=<job id> and the idempotency key after:<job id>:<output key>: a "
                "redelivered event or a retried attempt submits nothing twice.",
            ),
            Node(
                "farm",
                "Farm",
                160,
                640,
                sub="Deadline pools",
                icon="cloud",
                step=3,
                info="A job targets one DCC version; the farm's pools route it to nodes that have it. A node whose DCC "
                "does not match the lock's header refuses it.",
            ),
        ],
        [
            Edge("export", "orch", "OutputProduced"),
            Edge("orch", "lock", "query", step=2, both=True),
            Edge("hosts", "lock", "DCC probes", step=2),
            Edge("orch", "next", "submit_job", step=3),
            Edge("next", "farm", "submitted", step=3),
        ],
    )


# -- 12. Deadline ----------------------------------------------------------------------------

DEADLINE = """
from tgzr.farm.deadline.submit import DeadlineWebService, submit

web = DeadlineWebService("http://deadline:8081")
deadline_id = submit(session, job_id, web, pool="gpu")

# Deadline runs, on the worker:
#   tgzr run --org ORG --context ENTITY --profile dcc:blender
#       --lock HASH --background --entry ENTRY
#       --env TGZR_JOB_FRAMES=<STARTFRAME>-<ENDFRAME> -- FILE
# with TGZR_JOB_TOKEN, TGZR_JOB_ID, TGZR_ORG in its environment
"""


def deadline(s: SlideContext) -> None:
    s.title("The Deadline adapter")
    points(
        s,
        [
            "`tgzr.farm.deadline`: a **CommandLine** job per tgzr job",
            "`tgzr-deadline install-plugin <repository>`: the event plugin",
            "It reports starts, heartbeats, completion, failure",
            "Workers: `tgzr --headless`, an unmanaged home",
            "`tgzr envs ensure --lock`: the environment, ahead",
        ],
        x=160,
        y=230,
        w=620,
        size=26,
    )
    code(s, DEADLINE, 820, 230, 940, step=2, size=19, caption="tgzr.farm.deadline.submit")


SLIDES = [
    Slide(
        title="Automation",
        render=divider,
        steps=2,
        notes="""
This chapter covers the two ways work happens **without a person clicking**: reactors, which react to what
happens on an org, and farm jobs, which run batch work on render nodes.

A **reactor** is an external process. It is installed nowhere: it authenticates to the org as a *service*,
follows the event log over Server-Sent Events and calls module commands through the public API, exactly like
the desktop does. The SDK (`tgzr.orgs.reactors.sdk`) gives the loop, the checkpoint, automatic idempotency keys,
retries and dead letters; you write rules.

A **farm job** is "an entry point in a lock hash" (V3-D52): what to run, in which exact environment, for which
entity. The farm-neutral `jobs` module records its life as events; a farm manager such as Deadline schedules
it; a farm node runs it with a token that acts for the submitter on that job only.

The two meet in **orchestrators** (V3-D56): reactors that follow job events and submit the next jobs of a
pipeline, with environments the org resolves for the farm from what the farm hosts reported (V3-D57).
""",
    ),
    Slide(
        title="Automation at a glance",
        render=chapter_map,
        steps=4,
        notes="""
Hover a box for its role.

- **Step 1, the org.** It owns the event log and runs module commands. Nothing in this chapter is a special
  channel: reactors, farm adapters and nodes all use the org's public HTTP API.
- **Step 2, reactors.** A reactor reads `GET /events/stream` and calls `POST /commands`. It runs on a server of
  the studio, next to the org (`placement: org`) or on an enrolled machine (`placement: lan`), where
  `tgzr reactors supervise` starts it with a short service token and restarts it when it stops.
- **Step 3, jobs.** The `jobs` module is a record, not a scheduler: the farm manager schedules. The Deadline
  adapter turns a tgzr job into a Deadline CommandLine job; on the node, `tgzr run --lock <hash> --entry ...`
  runs the job's function in the environment it was submitted with.
- **Step 4, the helpers.** An orchestrator is a reactor that follows `jobs.Job` events and submits the next
  jobs. The watchdog is a small service that fails jobs that stopped giving signs of life.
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
    Slide(
        title="Farm jobs",
        render=farm_jobs,
        steps=3,
        notes="""
**A job** says what to run (`job_type`, `entry`, `params`), in which environment (`profile`, `lock_hash`) and
for which entity. Because the lock hash names an exact, immutable environment (chapter 7), a re-run of a job
runs with the same packages, and a node runs the artist's own plugins.

**The module is farm-neutral.** `tgzr.orgs.modules.jobs` records the life of a job as events and enforces its
rules; it does not schedule anything. Permissions are checked on the job's entity: `jobs:submit` and
`jobs:cancel` for contributors, `jobs:read` for viewers, `jobs:run` (the farm commands) for contributors, org
admins and services with `org:self#reactor`.

**Attempts and fencing.** Each farm command carries an `attempt`. A command of an older attempt is refused
(`stale attempt 2 (current 3)`). A failed job may start again with a higher attempt (the farm's retry); a
completed or cancelled one may not.

**Throttling.** Progress and heartbeats are always accepted, but only one `Progressed` per job per 30 s and one
`Alive` per minute become events: the log is not flooded by chatty nodes.

**Job tokens (V3-D33).** `jobs.token` gives the submitter, and only the submitter, a JWT signed by the org. It
acts as the submitter, for that one job's farm commands and for `GET /locks/{hash}`, until the job is finished;
it runs no queries. Events from the node carry the submitter as actor and `app = job:<id>`. Hand it to the farm
as an environment variable, never a refresh token.
""",
    ),
    Slide(
        title="A job's life",
        render=job_life,
        steps=3,
        notes="""
The job's event stream is its lifecycle; apps follow it with `@app.on_org_events("jobs.Job")`, reactors with a
rule on these event types.

1. **Submitted** (`submitted_by`, `caused_by`), then **ExternalIdRecorded** when the farm adapter has queued it.
2. **Started** for each attempt, with its node: the hook for "tell the owner's team it is running".
3. While it runs: **Progressed** and **Alive** (throttled), and **OutputProduced** for each output.
4. It ends **Completed** (`exit_code`, `outputs_ref`, `outputs`), **Failed** (`reason`, `logs_ref`) or
   **Cancelled**.

The dashed arrow is the farm's retry: a failed job can start again with attempt + 1, and everything the old
attempt sends afterwards is refused. The **watchdog** (`python -m tgzr.orgs.modules.jobs.watchdog --org URL
--client-id ID --client-secret-file F`) runs as a service and fails running jobs that gave no sign for
`--silent-for` seconds (default 600) with `reason="lost: ..."`; `jobs.lost` lists them. A node that comes back
later is fenced out (`job ... is failed`).

Node-side commands should carry idempotency keys like `<job id>:<attempt>:<seq>`, so a retried HTTP call is
applied once. Logs and large outputs are references (a storage path), never event data, and messages hold no
personal data: events cannot be erased.
""",
    ),
    Slide(
        title="Submitting a job",
        render=submitting,
        steps=2,
        notes="""
This is the reference Blender plugin's `submit_render` (`tgzr.dcc.blender.example`), with the farm set to
Deadline.

- `ctx.session` is an `OrgSession` acting as the artist (tokens from the local agent's broker).
- `ctx.lock_hash` is the environment Blender runs in. The node will build exactly that environment (`tgzr envs
  ensure --lock`) and run the same plugins: what renders on the farm is what the artist had.
- `entry` names a function (V3-D52). On the node, `tgzr run --entry tgzr.dcc.blender.example:render
  --background` starts Blender without its window, loads the plugins, calls `render(runtime)` and exits with
  its return code.
- `idempotency_key_for(...)` turns the parts into a stable key: clicking twice, or a retried HTTP call, submits
  one job.
- `params` is small JSON and lands in events, which are never erased: no personal data there.

After submitting, `session.query(jobs.job_token, {"id": job_id})` returns the job token to hand to the farm.
Inside a job, `tgzr.orgs.connect.script.current.session` acts with that token (`TGZR_JOB_TOKEN`) and
`current.job_id` names the job, so the job's own code can call `record_output`.
""",
    ),
    Slide(
        title="Pipelines: jobs chained by orchestrators",
        render=pipelines,
        steps=3,
        notes="""
**V3-D56.** A pipeline (export meshes from Blender, build a USD stage, render it) is **one job per step**, each
in its own environment. No helper runs other environments from inside a job. An **orchestrator** is a reactor
that follows the jobs' events and submits the next jobs: choreography, not a central workflow engine. The export
job knows nothing about what comes after it; each studio composes its pipeline in one place.

- Outputs arrive **as they are produced**: `record_output {attempt, key, data}` emits `OutputProduced`, so a job
  exporting 100 meshes triggers 100 next jobs as it goes, not after the last. The same key with the same data
  is a no-op; other data under a recorded key is refused. Data is small JSON: 16 KiB per output, 64 KiB for a
  job's `outputs`.
- The orchestrator submits with `caused_by=<job id>` (the chain shows) and the key `after:<job id>:<output key>`:
  a retried attempt re-emits the same keys and submits nothing twice.
- Outputs of an attempt that later fails stay facts; the orchestrator sees the attempt and decides per job type.

**V3-D57.** The orchestrator has no DCC, yet the next job needs a `dcc:blender` lock. It asks
`environments.context` with `farm: true`, the profile and a `dcc_version`; the org resolves with the newest
report of that version from an **enrolled host** (its Python target and bundled packages). Hosts report at
`tgzr reactors enroll`, when `tgzr reactors supervise` starts and with `tgzr reactors report-dccs`;
`org.host_dccs` lists the catalog. An unknown version is refused with the versions the farm has.
""",
    ),
    Slide(
        title="The Deadline adapter",
        render=deadline,
        steps=2,
        notes="""
`tgzr.farm.deadline` is the first farm adapter. It has two halves.

**Submit.** `submit(session, job_id, DeadlineWebService(url), pool=...)` reads the job from the org and posts a
Deadline **CommandLine** job running `tgzr run` with the job's org, entity, profile and lock hash, plus
`--background`, `--entry` and the frames when the job has them. `file` and `frames` default to the job's
`params`. The job's token, id and org go in the Deadline job's environment (`TGZR_JOB_TOKEN`, `TGZR_JOB_ID`,
`TGZR_ORG`). Deadline's id is recorded on the tgzr job (`record_external_id`).

**Report.** The TGZR event plugin (`tgzr-deadline install-plugin <repository>`, then enabled in Deadline Monitor)
reports each start (a new attempt), heartbeats during Deadline's house cleaning, completion and failure, with
the job's token. Its logic, `tgzr.farm.deadline.events`, uses the standard library only, because it runs in
Deadline's own Python.

**Workers.** A worker runs `tgzr --headless` on an unmanaged home with approved indexes (`tgzr managed-by none`,
`tgzr approve <index>`). With `TGZR_JOB_TOKEN` set and no member signed in, the agent fetches the job's lock with
the job token and picks the DCC install matching the lock's `# target:` header; `tgzr envs ensure --org <org>
--lock <hash>` can build it as a pre-task step.

Another farm needs the same two halves: a submit helper and something that reports the job's life.
""",
    ),
]

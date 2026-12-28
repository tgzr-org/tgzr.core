"""Chapter 5 of the Tech Deep Dive: the org, from the outside in.

What an org is, its modules (contract first), the path of a command, the API seen by a
client, members and identity, entities and access, settings, attention and messages, and
org links for working on a project with another organization.
"""

from __future__ import annotations

from ...deck import Slide, SlideContext
from .dkit import Edge, Node, chapter, concept, diagram, split

# -- 1. divider ----------------------------------------------------------------------------


def divider(s: SlideContext) -> None:
    chapter(
        s,
        5,
        "The org",
        "One Python service per organization: its modules, its API, its people, its entities "
        "and its links to other orgs.",
        ["modules", "commands and events", "the API", "members", "entities and access", "settings", "org links"],
    )


# -- 2. map --------------------------------------------------------------------------------


def chapter_map(s: SlideContext) -> None:
    s.title("The org, from the outside in")
    w, h = 300, 120
    xs = (160, 593, 1027, 1460)
    nodes = [
        Node(
            "clients",
            "Clients",
            xs[0],
            250,
            w,
            h,
            icon="laptop",
            sub="OrgSession",
            info="NiceApps, native apps, scripts, reactors and other orgs: every one talks to the org over "
            "HTTP only, through tgzr.orgs.connect.OrgSession, typed by the modules' contracts.",
        ),
        Node(
            "api",
            "HTTP API",
            xs[1],
            250,
            w,
            h,
            icon="globe",
            sub="/commands /queries",
            info="Command and query envelopes, Idempotency-Key, problem+json errors, the SSE stream of events, "
            "event JSON Schemas, /info, /me, /modules, /health.",
        ),
        Node(
            "modules",
            "Modules",
            xs[2],
            250,
            w,
            h,
            icon="puzzle",
            sub="contract + server",
            accent=True,
            info="Built-in modules (org, entities, access, settings, links...) and installed ones (tasks, "
            "messages, directory...): aggregates, command handlers, queries, projections, reactions, pages.",
        ),
        Node(
            "store",
            "Event store",
            xs[3],
            250,
            w,
            h,
            icon="history",
            sub="SQLite, PostgreSQL",
            info="One append-only log of events per org, with positions, idempotency keys and per-person "
            "encryption (tgzr.orgs.eventstore). Every change is an event.",
        ),
        Node(
            "identity",
            "Members",
            xs[1],
            510,
            w,
            h,
            icon="person",
            sub="OIDC, groups",
            step=2,
            info="People sign in through OIDC and are members (invited, or through open membership) in "
            "groups; machines are services with credentials issued by the org.",
        ),
        Node(
            "access",
            "Access",
            xs[2],
            510,
            w,
            h,
            icon="tree",
            sub="entities, tuples",
            step=2,
            info="The tree of typed entities (project, episode, shot, task) and relation tuples inherited down "
            "it; a closure index answers each permission check in one query.",
        ),
        Node(
            "projections",
            "Projections",
            xs[3],
            510,
            w,
            h,
            icon="chart",
            sub="read models",
            step=2,
            info="Tables built from the events by followers, in log order; queries read them. They can be "
            "rebuilt from the log at any time.",
        ),
        Node(
            "settings",
            "Settings",
            xs[1],
            780,
            w,
            h,
            icon="bell",
            sub="and attention",
            step=3,
            info="Settings inherited down the entity tree (V3-D49), the attention count behind the org's "
            "badge, the messages module.",
        ),
        Node(
            "links",
            "Other orgs",
            xs[3],
            780,
            w,
            h,
            icon="link",
            sub="org links",
            step=3,
            info="Org links: another org acts here as an org, with the relations this org granted it; "
            "service connections; the publisher policy.",
        ),
    ]
    edges = [
        Edge("clients", "api", "envelopes"),
        Edge("api", "modules", "handlers"),
        Edge("modules", "store", "events"),
        Edge("api", "identity", "who calls", step=2),
        Edge("modules", "access", "on= checks", step=2),
        Edge("store", "projections", "followers", step=2),
        Edge("settings", "access", "down the tree", step=3, dashed=True),
        Edge("links", "access", "grants", step=3, dashed=True),
    ]
    diagram(s, nodes, edges)
    s.text("Hover a box for what it is.", 160, 945, 1600, size=22, align="center", classes="opacity-60", step=3)


# -- 3. what an org is -----------------------------------------------------------------------


def what_org(s: SlideContext) -> None:
    concept(
        s,
        "What an org is",
        subtitle="One service per organization, isolated from every other org",
        used=[
            "One org per organization: a studio, a vendor, a community",
            "Members open it from the org rail of the TGZR desktop",
            "Admins use its admin UI at `/adminui`: members, services, entities, access, links, modules",
            "Operators run the Docker image, or `tgzr.orgs.org run`",
        ],
        built=[
            "`tgzr.orgs.org`: one Python service (FastAPI, NiceGUI admin UI)",
            "One append-only event log, in SQLite or PostgreSQL",
            "Projections: tables built from the log, rebuildable",
            "Built-in modules: `org`, `entities`, `access`, `settings`, `links`, `edge_requirements`, `user_documents`",
            "Other modules load only from trusted publishers",
        ],
        dev=[
            "`tgzr.orgs.org init ../dev-org --organization Dev`",
            "`tgzr.orgs.org modules install ../my-module`",
            "`tgzr.orgs.org run`, then `GET /modules`, `GET /health`",
            "CLI groups: `members`, `services`, `followers`, `schemas`",
        ],
    )


# -- 4. modules --------------------------------------------------------------------------------


def modules(s: SlideContext) -> None:
    concept(
        s,
        "Modules",
        subtitle="Contract-first packages that add a domain under one namespace",
        used=[
            "Each feature is a module: `tasks`, `messages`, `directory`",
            'The operator installs it: `modules install "pkg[org]"`',
            "The hub advertises modules; it does not install them (V3-D42)",
            "Apps name the modules they need: `tasks>=1,<2` (V3-D40)",
        ],
        built=[
            "`contract.py`: events, models, `CommandRef` / `QueryRef`; pydantic only (V3-D10)",
            "`server.py`: `Module(...)`, aggregates, handlers, projections, reactions, pages",
            "The `[org]` extra holds what the server side needs",
            "Entry point `tgzr.orgs.modules`; module API 2 (V3-D30)",
        ],
        dev=[
            "Copy `tgzr.orgs.modules.tasks`: the reference module",
            "Read other modules only through their events",
            "`schemas export` / `schemas check`: committed event schemas",
            "`edge_requirements=` deploys the module's apps to desktops",
            "`@module.page`: a remote UI document, no code on the client",
        ],
    )


# -- 5. contract ---------------------------------------------------------------------------------

CONTRACT = """
from pydantic import BaseModel
from tgzr.orgs.contract import CommandRef, DomainEvent, QueryRef


class TaskAssigned(DomainEvent):
    TOPIC = "tasks.Assignment.Assigned"  # stored: never change it
    person_id: str


class AssignTask(BaseModel):
    person_id: str


assign_task = CommandRef[AssignTask]("tasks.Assignment.assign")
board = QueryRef[BoardParams, list[TaskRow]]("tasks.board")
"""


def contract_slide(s: SlideContext) -> None:
    split(
        s,
        "A module's contract",
        [
            "What clients need, importable **without the org**",
            "Events are pydantic models: **public API**, changed additively",
            "A command is `<ns>.<Aggregate>.<command>`, a query `<ns>.<name>`",
            "`pip install tgzr.orgs.modules.tasks`: the contract only",
            "`tgzr.orgs.modules.tasks[org]`: the server side too",
        ],
        CONTRACT,
        caption="tgzr/orgs/modules/tasks/contract.py (excerpt)",
    )


# -- 6. server side ------------------------------------------------------------------------------

SERVER = """
class Assignment(OrgAggregate):
    TOPIC = "tasks.Assignment"  # stream id: the task entity's id
    Completed = contract.TaskCompleted

    @event(Completed)
    def _complete(self) -> None:
        self.done = True


@module.command(
    contract.complete_task, aggregate=Assignment,
    permission="tasks:write", on=entity_on, extends="task",
)
def complete(ctx: CommandCtx, task: Assignment, payload: NoPayload):
    if not task.done:
        task._complete()
"""


def server_slide(s: SlideContext) -> None:
    split(
        s,
        "The server side: an aggregate, a command",
        [
            '`module = Module(namespace="tasks", version=..., publisher=...)`',
            "An aggregate's events are its only state",
            "`@event` methods emit the event, and replay it",
            "The handler is bound to the contract's `CommandRef`",
            "The org checks `tasks:write` on the task **before** it runs",
            '`CommandRejected("why")` refuses: `400 rejected`',
        ],
        SERVER,
        caption="tgzr/orgs/modules/tasks/server.py (excerpt)",
    )


# -- 7. projections and reactions ----------------------------------------------------------------

PROJECTION = """
class BoardProjection(Projection):
    name = "tasks.board"
    metadata = metadata  # tables tasks_assignments, tasks_people
    event_types = frozenset({"tasks.Assignment.Completed", ...})

    def handle(self, conn, ev: StoredEvent) -> None:  # never commits
        row = assignments.c.task_id == ev.stream_id
        if ev.event_type == "tasks.Assignment.Completed":
            q = update(assignments).where(row).values(done=True)
            conn.execute(q)

@module.reaction("directory.Person.Archived")
def unassign_archived_person(ctx: ReactionCtx, ev: StoredEvent):
    ...  # for each open task t of the archived person:
    ctx.dispatch("tasks.Assignment", "unassign",
                 {"reason": "assignee archived"}, aggregate_id=t)
"""


def projections_slide(s: SlideContext) -> None:
    split(
        s,
        "Projections and reactions",
        [
            "A **projection** turns events into tables, in log order",
            "It may read other modules' events: `directory.Person.*`",
            "A failing projection **halts**; `followers resume|skip|rebuild`",
            "A **reaction** runs once per event and dispatches its own commands",
            "A failing reaction parks the event in the **dead letters**",
        ],
        PROJECTION,
        caption="tasks: projection and reaction (simplified)",
        code_size=19,
    )


# -- 8. the path of a command ----------------------------------------------------------------------


def command_path(s: SlideContext) -> None:
    s.title("The path of a command")
    w, h = 300, 120
    xs = (160, 593, 1027, 1460)
    nodes = [
        Node(
            "client",
            "Client",
            xs[0],
            250,
            w,
            h,
            icon="laptop",
            sub="session.command()",
            info="OrgSession validates the payload with the contract's model, then posts the envelope with the "
            "caller's token and, when given, an Idempotency-Key.",
        ),
        Node(
            "api",
            "POST /commands",
            xs[1],
            250,
            w,
            h,
            icon="globe",
            sub="envelope",
            info="{command, aggregate_id, expected_version, payload}. With a known Idempotency-Key the first "
            "result is returned again (replayed: true), and nothing runs twice.",
        ),
        Node(
            "check",
            "Permission",
            xs[2],
            250,
            w,
            h,
            icon="lock",
            sub="on= object",
            info="The bus checks one permission on one object (on=, default org:self) before anything is "
            "loaded. Refused: 403 permission_denied, naming the permission and the object.",
        ),
        Node(
            "handler",
            "Handler",
            xs[3],
            250,
            w,
            h,
            icon="code",
            sub="the aggregate",
            info="The aggregate is loaded from its events, the handler runs and emits new events, or raises "
            "CommandRejected (400). A stale expected_version answers 409 conflict.",
        ),
        Node(
            "store",
            "Event store",
            xs[3],
            520,
            w,
            h,
            icon="history",
            sub="append",
            step=2,
            info="The new events are appended in one transaction, with the actor, the app and the module in "
            "columns. The answer carries command_id, aggregate_id, position and the event ids.",
        ),
        Node(
            "sse",
            "SSE stream",
            xs[1],
            520,
            w,
            h,
            icon="spark",
            sub="GET /events/stream",
            step=4,
            info="Subscribers get the events they may read, live, resumable with Last-Event-ID. Clients and "
            "reactors react to them.",
        ),
        Node(
            "projections",
            "Projections",
            xs[3],
            780,
            w,
            h,
            icon="chart",
            sub="read models",
            step=3,
            info="Followers apply the events to the module's tables, in order. A query with min_position waits "
            "for them (up to 2 s), then answers 503 projection_lagging.",
        ),
        Node(
            "reactions",
            "Reactions",
            xs[2],
            780,
            w,
            h,
            icon="gift",
            sub="exactly once",
            step=3,
            info="Module code run once per matching event: the commands it dispatches are saved with its "
            "position. After its retries a failing event goes to the dead letters.",
        ),
    ]
    edges = [
        Edge("client", "api", "envelope"),
        Edge("api", "check", "on="),
        Edge("check", "handler", "allowed"),
        Edge("handler", "store", "events", step=2),
        Edge("store", "projections", "followers", step=3),
        Edge("store", "reactions", "", step=3),
        Edge("store", "sse", "readable events", step=4),
        Edge("sse", "client", "", step=4),
    ]
    diagram(s, nodes, edges)


# -- 9. the API -------------------------------------------------------------------------------------


def api_slide(s: SlideContext) -> None:
    concept(
        s,
        "The API seen by a client",
        subtitle="Envelopes, idempotency, problem documents, Server-Sent Events",
        used=[
            "`POST /commands`: `{command, aggregate_id, payload}`",
            "`POST /queries`: `{query, params, min_position}`",
            "`GET /queries/<ns>/<name>?...`: the same, for a browser",
            "`GET /events/stream`: live events, resumable (V3-D11)",
            "Errors: `application/problem+json`, stable codes",
        ],
        built=[
            "Envelopes and problems live in `tgzr.orgs.contract` (V3-D9)",
            "`Idempotency-Key`: a retry returns the first result (V3-D7)",
            "The same key with another request: `idempotency_key_reused`",
            "`min_position` waits for projections, or `projection_lagging`",
            "The stream sends only the events the caller may read",
        ],
        dev=[
            "`OrgSession`: typed calls, retries, errors as `ProblemError`",
            "`idempotency_key_for(cause, ...)`: keys from what caused a call",
            "`GET /schemas/<type>/v<N>`: each event's JSON Schema (V3-D8)",
            "`GET /modules`: commands, queries, events, permissions",
        ],
    )


# -- 10. OrgSession -------------------------------------------------------------------------------

SESSION = """
from tgzr.orgs.connect import ClientCredentials, OrgSession
from tgzr.orgs.connect import idempotency_key_for
from tgzr.orgs.contract import ProblemError
from tgzr.orgs.modules.tasks import contract as tasks

tokens = ClientCredentials.for_org(url, client_id, client_secret)
with OrgSession(url, tokens) as session:
    try:
        key = idempotency_key_for("bot", event_id)
        session.command(tasks.complete_task, {}, aggregate_id=task_id,
                        idempotency_key=key)
    except ProblemError as e:
        print(e.code, e)  # permission_denied, and why
    rows = session.query(tasks.board, tasks.BoardParams())
    for ev in session.stream(event_types=[tasks.TaskCompleted.TOPIC]):
        print(ev.position, ev.stream_id)
"""


def session_slide(s: SlideContext) -> None:
    split(
        s,
        "Calling the org with OrgSession",
        [
            "`tgzr.orgs.connect`: one client for every kind of caller",
            "People: `OrgConnection` (PKCE, tokens in the OS keyring)",
            "Services: `ClientCredentials.for_org(...)`",
            "Code in a native app: `script.current.session`",
            "Typed: the payload is validated before it is sent",
            "Retries only what is safe: queries, keyed commands",
        ],
        SESSION,
        caption="a service completing a task, then following tasks",
        code_size=19,
    )


# -- 11. members and identity --------------------------------------------------------------------


def members_slide(s: SlideContext) -> None:
    concept(
        s,
        "Members and identity",
        subtitle="People sign in through OIDC; the org decides who is a member and what they may do",
        used=[
            "Sign in through the identity provider, in the desktop (PKCE)",
            "Admins invite by email: `org.Member.invite`, `members invite`",
            "Open membership: anyone of the issuer joins, in the policy's groups (V3-D38)",
            "Suspend or remove: access ends at once, open streams too",
        ],
        built=[
            "The same person in every org: `<issuer>|<subject>`",
            "Relations on `org:self`: `admin`, `member`, `storage:manager`...",
            "Groups are tuples, and nest: `group:<name>#member`",
            "The seed writes each tuple once: `org:self#member@*`",
            "Services: credentials the org issues, `POST /services/token` (V3-D55, chapter 6)",
        ],
        dev=[
            "`ctx.member_id`, `ctx.module.member_names(ids)` in handlers",
            '`group_members("layout")`: a group\'s active members',
            "`GET /me`: the caller's kind, groups and relations",
            "`tgzr.orgs.org services create` for a reactor",
        ],
    )


# -- 12. entity tree and relations ----------------------------------------------------------------


def entity_tree(s: SlideContext) -> None:
    s.title("The entity tree and its relations")
    tw, th = 340, 90
    nodes = [
        Node(
            "project",
            "SHOW",
            160,
            230,
            tw,
            th,
            icon="folder",
            sub="project",
            info="Entity types are data (entities.EntityType.define): the minimal template seeds project and "
            "task; admins add episode, shot, asset... with their allowed parents and attribute schemas.",
        ),
        Node(
            "episode",
            "EP03",
            160,
            380,
            tw,
            th,
            icon="folder",
            sub="episode",
            info="entities.Entity.create {type, code, parent_id, name, attributes}; the org refuses a parent "
            "the type does not allow, or a code that does not match its pattern.",
        ),
        Node(
            "shot",
            "SH010",
            160,
            530,
            tw,
            th,
            icon="cube",
            sub="shot",
            info="Modules add their own state to an entity type with an extension aggregate (extends=): its "
            "stream id is the entity's id.",
        ),
        Node(
            "task",
            "comp",
            160,
            680,
            tw,
            th,
            icon="check",
            sub="task",
            info="tasks.Assignment extends task entities: who it is assigned to, whether it is done.",
        ),
        Node(
            "viewer",
            "A supervisor views the whole show",
            860,
            230,
            900,
            th,
            icon="eye",
            sub="entity:SHOW#viewer@user:<issuer>|<subject>",
            step=2,
            info="A tuple: object#relation@subject. Every relation but owner is inherited by the children, so "
            "this viewer sees every episode, shot and task under the project.",
        ),
        Node(
            "group",
            "The compositors work on episode 3",
            860,
            380,
            900,
            th,
            icon="group",
            sub="entity:EP03#contributor@group:compositors#member",
            step=3,
            info="Granted to a group's members (a userset). Granted with access.Tuple.grant (access:admin, "
            "checked on the object: a project manager grants on their subtree only).",
        ),
        Node(
            "inherited",
            "So they may complete comp",
            860,
            680,
            900,
            th,
            icon="key",
            sub="tasks:write is bound to contributor on entity",
            step=4,
            info="The module binds each permission to relations: tasks:write to contributor on entity (or admin "
            "on org). Admins can override a binding with access.Binding.set.",
        ),
        Node(
            "closure",
            "Closure index: one indexed query per check",
            160,
            850,
            1600,
            100,
            icon="tree",
            sub="access_closure, kept with the tree in the same transaction (V3-D17)",
            step=5,
            info="The closure is a projection of tuples and the tree: a check or a row filter is one indexed "
            "lookup, never a walk up the tree. owner < manager < editor < contributor < viewer; no deny tuples.",
        ),
    ]
    edges = [
        Edge("project", "episode"),
        Edge("episode", "shot"),
        Edge("shot", "task"),
        Edge("viewer", "project", "viewer", step=2),
        Edge("group", "episode", "contributor", step=3),
        Edge("inherited", "task", "inherited", step=4, dashed=True),
    ]
    diagram(s, nodes, edges)


# -- 13. checking access ----------------------------------------------------------------------------

ACCESS = """
module = Module(
    namespace="tasks", version=__version__, publisher="platform",
    permissions={
        "tasks:read": {"entity": "viewer", "org": "member"},
        "tasks:write": {"entity": "contributor", "org": "admin"},
    },
)

# one task: checked on entity:<task id> before the handler runs
@module.command(contract.complete_task, aggregate=Assignment,
                permission="tasks:write", on=entity_on)

# many tasks: one WHERE clause keeps the rows the caller may read
q = q.where(ctx.visible(t.c.id, "tasks:read"))
"""


def access_slide(s: SlideContext) -> None:
    split(
        s,
        "Checking access: on= and visible rows",
        [
            "**Bindings**: which relations grant each permission",
            "**`on=`**: the object of the check, `org:self` by default",
            "For a creating command, check on the **parent** entity",
            "**`ctx.visible(col, permission)`** filters query rows",
            "Handlers never add their own checks",
            "Refused: `403 permission_denied` with the permission, the "
            "object and why; `access.check` and `access.who` explain",
        ],
        ACCESS,
        caption="tasks: bindings, a command, a query filter",
    )


# -- 14. settings, attention, messages --------------------------------------------------------------


def settings_slide(s: SlideContext) -> None:
    concept(
        s,
        "Settings, attention, messages",
        subtitle="Configuration down the tree, a badge per org, messages between members",
        used=[
            "Settings set on the org root or any entity, overridden lower",
            "Frame rate, color space, storage roots: what modules declare",
            "The badge on the org card: `org.attention` for the member",
            "Messages: inbox, outbox, read receipts, categories (V3-D45)",
        ],
        built=[
            "`settings` builtin: per field the closest level wins (V3-D49)",
            "`settings.effective` says where each value comes from",
            "`org.attention` sums each module's `attention` count",
            "Messages: one delivery per recipient, readable by its owner only",
        ],
        dev=[
            '`SettingsKeyRef[Model]("acme.project")` in the contract',
            "`Module(settings=[SettingsKey(ref, title=..., write=...)])`",
            "`session.settings(ref, entity_id)`, `app.context.settings(ref)`",
            "`module.attention = fn`: a `QueryCtx -> int`",
            "`messages.Message.send`, `messages.inbox`",
        ],
    )


# -- 15. org links ----------------------------------------------------------------------------------


def links_slide(s: SlideContext) -> None:
    s.title("Org links: one org acts in another")
    w, h = 400, 130
    left, right = 160, 1360
    nodes = [
        Node(
            "requester",
            "Studio org",
            left,
            240,
            w,
            h,
            icon="building",
            sub="the requesting org",
            info="An admin asks for a link: POST /links {target_url, connections}. The org records "
            "links.Link.Requested (outgoing) and calls the target with a token signed with its "
            "own key.",
        ),
        Node(
            "target",
            "Vendor org",
            right,
            240,
            w,
            h,
            icon="building",
            sub="the target org",
            accent=True,
            info="POST /links/requests: the target checks that both orgs use the same OIDC issuer, and the "
            "signature with the key it reads at the requester's address, then records the request as pending. "
            "An org that cannot be reached sends its key, and the two admins confirm it with a code.",
        ),
        Node(
            "accept",
            "Accepted, with grants",
            right,
            500,
            w,
            h,
            icon="check",
            sub="links.Link.Accepted",
            step=2,
            info="The target's admin accepts with grants (relations and service connections), or refuses; an "
            "auto-accept policy (links.Policy.set) can accept at once. The grants become tuples to "
            "org:link:<id> in the same transaction.",
        ),
        Node(
            "established",
            "Established",
            left,
            500,
            w,
            h,
            icon="link",
            sub="links.Link.Established",
            step=3,
            info="The target calls back POST /links/{id}/accepted; the requester then asks the target, at "
            "its address, what it granted. At most one established link per pair of orgs.",
        ),
        Node(
            "acts",
            "Acts as an org",
            left,
            760,
            w,
            h,
            icon="key",
            sub="its org token",
            step=4,
            info="The studio org's token resolves, in the vendor org, to a principal of kind link whose only "
            "subject is org:link:<id>. Its events have the studio org's address as actor.",
        ),
        Node(
            "granted",
            "Only what was granted",
            right,
            760,
            w,
            h,
            icon="lock",
            sub="contributor on one project",
            step=4,
            info="The link principal holds only the relations the target granted, for example "
            "entity:<project>#contributor@org:link:<id>. "
            "Everything else answers 403. Either side revokes the link: the tuples and connections go at once.",
        ),
    ]
    edges = [
        Edge("requester", "target", "1. request, with its own org token"),
        Edge("target", "accept", "2. admin or policy", step=2),
        Edge("accept", "established", "3. accepted", step=3),
        Edge("acts", "granted", "4. commands and queries, checked like anyone's", step=4),
        Edge("established", "acts", "", step=4),
    ]
    diagram(s, nodes, edges)


# -- 16. collaborating on a project ------------------------------------------------------------------


def collaboration(s: SlideContext) -> None:
    concept(
        s,
        "Working on a project with another org",
        subtitle="Orgs stay isolated: links connect orgs, invitations connect people",
        used=[
            "The vendor org grants the studio org `contributor` on one "
            "project: the studio org acts there, and only there",
            "People are never linked (V3-D38): invite them, they are members",
            "Both orgs keep their own data, members and modules",
            "Unlink, or remove a member: access ends at once",
        ],
        built=[
            "The `links` builtin: each org signs with its own key, found at its address or confirmed with a code",
            "Same OIDC issuer required; other issuers are refused",
            "Grants: relations to `org:link:<id>`, service connections",
            "Service connections: an app of one org gets the other org's "
            "token for its user, from the agent's token broker",
            "Bridges (`tgzr.orgs.reactors.sdk.bridge`) mirror events when each side keeps its own copy",
        ],
        dev=[
            "Admin UI, Links page; `POST /links`, `/links/{id}/accept`",
            "`links.Policy.set {auto_accept, default_grants}`",
            "**Publisher policy**: `org.PublisherPolicy.set`; linking never implies publisher trust (V3-D26)",
            "`tgzr managed-by <org url>`, `tgzr approve <index url>`",
        ],
        size=24,
    )


# -- the slides ---------------------------------------------------------------------------------------

SLIDES = [
    Slide(
        title="Chapter 5: The org",
        render=divider,
        steps=2,
        notes="This chapter opens the org, the server side of TGZR, from the outside in. An **org** is one "
        "Python service per organization (`tgzr.orgs.org`): a studio, a vendor, a community each run their own, "
        "and orgs stay isolated from one another unless they are explicitly linked.\n\n"
        "We start with what an org is and how it is extended: **modules**, built contract first. Then we follow "
        "a command from a client down to the event store and back out to projections, reactions and the SSE "
        "stream, and look at the API exactly as a client sees it, with `OrgSession`.\n\n"
        "The second half is about people and data: members and identity (OIDC, invitations, open membership, "
        "groups), the entity tree with its relation-based access, settings inherited down the tree, the "
        "attention count behind the org's badge, and the messages module. We end with **org links**, the way two "
        "organizations work together on a project while each keeps its own org.\n\n"
        "Machines (services, reactors, hosts) are chapter 6; the event store itself is described in more depth "
        "later in the deck.",
    ),
    Slide(
        title="The org, from the outside in",
        render=chapter_map,
        steps=3,
        notes="The map of the chapter. **Clients** (NiceApps, native apps, scripts, reactors, other orgs) only "
        "ever talk HTTP to the **API**: command and query envelopes, an SSE stream of events, problem documents "
        "for errors. The API hands commands to the **modules**' handlers, and every change becomes an **event** "
        "appended to the org's one log, in SQLite or PostgreSQL.\n\n"
        "Step 2: who calls is a **member** (a person signed in through OIDC) or a service; what they may do is "
        "decided by **access**: relation tuples on the **entity tree**, read through a closure index, checked "
        "on the object a command names (`on=`). **Projections** are the read side: followers apply the events, "
        "in order, to tables that queries read.\n\n"
        "Step 3: **settings** are folded down the same entity tree (V3-D49), and the attention count gives the "
        "badge of the org card on the desktop. **Other orgs** connect only through links: the linked org acts "
        "as an org, with exactly the relations it was granted.\n\n"
        "Hover each box for a one-line description; each one has its own slide in this chapter.",
    ),
    Slide(
        title="What an org is",
        render=what_org,
        steps=3,
        notes="An org is **one Python service per organization** (`tgzr.orgs.org`): a FastAPI application with "
        "a NiceGUI admin UI mounted at `/adminui`, and one append-only event log stored in **SQLite** (the "
        "default, fine for a small studio) or **PostgreSQL** (`init --db postgres`). It ships as a Docker image "
        "(`ghcr.io/tgzr-org/tgzr-org:<version>`, built from `deploy/Dockerfile`); the org project (its "
        "`pyproject.toml`, lockfile, `.env`, secrets and data) lives in a volume, so installed modules persist "
        "and stay pinned. Production servers run on Linux (V3-D31).\n\n"
        "**Built-in modules** are always loaded and their namespaces are reserved: `org` (members, services, module "
        "changes, the publisher policy, reactor declarations), `entities`, `access`, `settings`, "
        "`links`, `edge_requirements` (the apps desktops need) and "
        "`user_documents` (per-member app documents synced across machines).\n\n"
        "Other modules are installed by the operator (`tgzr.orgs.org modules install`), and loaded only if their "
        "`publisher` is one of the org's **trusted publishers** and the package came from that publisher's "
        "index: modules run inside the org process with full access.\n\n"
        "For development: `tgzr.orgs.org init` creates an org project (`--admin-email` makes you its first "
        "admin, `--allow-local-modules` lets you install a folder editable), `run` starts it, `GET /health` "
        "shows followers and dead letters.",
    ),
    Slide(
        title="Modules",
        render=modules,
        steps=3,
        notes="A **module** is an ordinary Python package that adds a domain under one **namespace**: its "
        "permissions are `tasks:*`, its tables `tasks_*`, its events, commands and queries `tasks.*`. It is "
        "built **contract first** (V3-D10, module API 2, V3-D30):\n\n"
        "- `contract.py` holds what clients need: the event models, the payload, params and result models, and "
        "typed `CommandRef` / `QueryRef` handles. It imports only pydantic and `tgzr.orgs.contract`, so NiceApps, "
        "reactors and code inside native apps depend on the base package and call the module typed, without the org.\n"
        "- `server.py` defines `module = Module(...)` with the aggregates, handlers, projections, reactions and "
        "pages. Its dependencies go in the `[org]` extra; the org installs `pkg[org]`. It imports only from "
        "`tgzr.orgs.org.modules`.\n\n"
        "The org finds modules through the `tgzr.orgs.modules` entry point group. Each module has its own "
        "Alembic history for its tables, run on install and upgrade. `Module(version=...)` is published in "
        "`GET /info`; apps declare the modules their pages need as specs over the namespace and that version "
        "(`tasks>=1,<2`, V3-D40), and the hub shows them.\n\n"
        "Rules the org enforces: a module commands and loads only its own aggregates and reads other modules "
        "only through their **events**, into its own projections. `edge_requirements=` names the NiceApps the "
        "module needs on the desktops; `@module.page` serves remote UI documents (JSON, no code).",
    ),
    Slide(
        title="A module's contract",
        render=contract_slide,
        steps=2,
        notes="The contract of the first-party `tasks` module, shortened. An **event** is a frozen pydantic "
        "model (`DomainEvent`) whose `TOPIC` is its stored type: never change it. Events are **public API**: "
        "other modules, reactors and clients read them, so they change additively (a new field with a default). "
        "A breaking change needs `class_version = N+1` with an upcaster, and a major version of the module. "
        "Each event type has a committed JSON Schema per version (`schemas/events/<type>/v<N>.json`), written "
        "by `tgzr.orgs.org schemas export` and verified by `schemas check` (V3-D8); personal fields are marked "
        "`x-tgzr-personal` and encrypted per person.\n\n"
        '`CommandRef[AssignTask]("tasks.Assignment.assign")` names a command on the `tasks.Assignment` '
        "aggregate and its payload model; `creates=True` marks a command that creates its aggregate (sent "
        "without an `aggregate_id`). `QueryRef[Params, Result]` names a query, and the result type can be any "
        "type pydantic validates (`list[TaskRow]`).\n\n"
        "Packaging: the base install of `tgzr.orgs.modules.tasks` depends on `tgzr.orgs.contract` and the "
        "`directory` contract only; the `[org]` extra adds `tgzr.orgs.org`. The monorepo checks that each "
        "contract imports in a clean venv with pydantic only (`tgzr.tools.devops ci contracts`).",
    ),
    Slide(
        title="The server side: an aggregate, a command",
        render=server_slide,
        steps=2,
        notes="`tasks.Assignment` is an **extension aggregate**: it adds state to `task` entities, and its "
        "stream id is the task entity's id. Its events (`contract.TaskCompleted`...) are assigned from the "
        "contract, and its state is only what its events say: loading it replays them.\n\n"
        "An `@event(Cls)` method is both the **trigger** (its arguments are validated into a new event) and the "
        "**mutator** (applied on replay). Who acted, from which app and module, is recorded by the org in the "
        "event's columns, never in its fields.\n\n"
        "`@module.command(contract.complete_task, ...)` binds the handler to the contract's handle, so its name "
        "and payload model cannot drift from what clients call. `permission=` is checked by the bus on the "
        'object `on=` names, before the handler runs; `extends="task"` makes the bus check that the entity '
        "exists and has that type, and creates the extension on its first command (`OrgAggregate.blank`).\n\n"
        "Handlers are written to be idempotent (completing a done task emits nothing), raise "
        '`CommandRejected("why")` for domain refusals (`400 rejected`), and never add permission checks of '
        'their own. In the real module the `Module(...)` call also names `org_api=">=3,<4"`, '
        '`requires=("directory",)`, the migrations folder and the permission bindings.',
    ),
    Slide(
        title="Projections and reactions",
        render=projections_slide,
        steps=2,
        notes="The **read side**. A projection is a set of tables (`tasks_assignments`, `tasks_people`) built "
        "from events by a **follower** that reads the log in order and keeps its position. `event_types` limits "
        "what it reads (the filter runs in SQL). `handle` must depend only on the events, must not commit, and "
        "can read **other modules' events**: the tasks board keeps its own copy of the directory's people "
        "(`directory.Person.Registered`, `Renamed`, `Archived`). That is the only way to use another module's "
        "data. A projection that copies personal fields says `holds_personal_data = True`, so erasing a person "
        "rebuilds it.\n\n"
        "A failing projection is retried with backoff, then **halts** (a skipped event would make the read "
        "model silently wrong); `/health` reports it and an admin runs `tgzr.orgs.org followers resume`, "
        "`skip` or `rebuild` once the code is fixed.\n\n"
        "A **reaction** runs module code **exactly once** per matching event: the commands it dispatches "
        "(`ctx.dispatch`, own aggregates only) are saved atomically with its position. A failing event is "
        "retried, then parked in the **dead letters** (`followers dead-letters`, `followers retry <id>`) and the "
        "reaction goes on. Here, archiving a person in the directory unassigns their open tasks. Work that "
        "crosses several modules' commands, or runs outside the org, belongs in a reactor (chapter 6).",
    ),
    Slide(
        title="The path of a command",
        render=command_path,
        steps=4,
        notes="One command, end to end. The client (`session.command(ref, payload)`) validates the payload with "
        "the contract's model and posts the **envelope** `{command, aggregate_id, expected_version, payload}` "
        "to `POST /commands`, with the caller's bearer token and optionally an `Idempotency-Key`.\n\n"
        "The org authenticates the token (a member, a service, a link principal), then the bus checks **one "
        "permission on one object** (`on=`). The check runs before anything is loaded, so a refusal does not "
        "reveal whether the aggregate exists. The handler runs on the loaded aggregate and emits events, which "
        "are **appended in one transaction** with the idempotency record; the answer carries `command_id`, "
        "`aggregate_id`, `position` and the event ids. A retry with the same key returns that answer again "
        "with `replayed: true` (V3-D7).\n\n"
        "Step 3: **followers** pick the events up in log order: projections update their tables, reactions "
        "dispatch follow-up commands exactly once. A query sent with `min_position` (the position the command "
        "returned) waits up to 2 seconds for its projections, so a client reads its own writes.\n\n"
        "Step 4: `GET /events/stream` pushes each event to every subscriber allowed to read it (V3-D11): the "
        "desktop's apps, reactors, other tools. That closes the loop.",
    ),
    Slide(
        title="The API seen by a client",
        render=api_slide,
        steps=3,
        notes="The org's API is small and generic: the same two envelopes for every module (V3-D9), instead "
        "of one REST route per command. `POST /commands` answers `{command_id, aggregate_id, position, events, "
        "replayed}`; `POST /queries` answers `{position, result}`, and `GET /queries/<ns>/<name>` runs the same "
        "query with flat parameters, answering the result alone.\n\n"
        "**Idempotency** (V3-D7): an `Idempotency-Key` header, scoped to the caller and kept 7 days, makes a "
        "retried command return its first result (`Idempotent-Replayed: true`). Reactors always send one, "
        "derived from the event that caused the call (`idempotency_key_for`).\n\n"
        "**Errors** are RFC 9457 problem documents, `application/problem+json`, with a stable `type` "
        "(`https://tgzr.net/problems/<code>`): `not_found`, `validation`, `permission_denied` (naming the "
        "permission and the object), `rejected`, `conflict`, `idempotency_key_reused`, `projection_lagging`, "
        "`rate_limited`... Clients raise them as `ProblemError`.\n\n"
        "**Subscriptions** are Server-Sent Events (V3-D11): `GET /events/stream` with filters on event types, "
        "streams and access objects, resumed with `Last-Event-ID`. The org closes a stream with "
        "`tgzr.token_expired` or `tgzr.access_revoked`. `GET /events` pages through the same log.\n\n"
        "Discovery: `GET /modules` lists every module's commands, queries, pages, events and permissions; "
        "`GET /schemas/<type>/v<N>` serves each event's JSON Schema (V3-D8).",
    ),
    Slide(
        title="Calling the org with OrgSession",
        render=session_slide,
        steps=2,
        notes="`tgzr.orgs.connect.OrgSession` is the one client of the org API. It takes the org's URL and a "
        "**token source**: `OrgConnection` for a person (PKCE sign-in and refresh, tokens in the OS keyring), "
        "`ClientCredentials.for_org(url, client_id, secret)` for a service (an org-issued credential `tgzr-svc-...` "
        "is exchanged at `POST /services/token`, V3-D55), `StaticToken` for tests. Code started by the agent "
        "(inside a native app) uses `tgzr.orgs.connect.script.current.session`, acting as the member through the agent's "
        "token broker; a NiceApp gets its session from the client.\n\n"
        "With a `CommandRef` the payload is validated before anything is sent; with a `QueryRef` the result is "
        "parsed into the contract's result type. Every error answer is raised as `ProblemError` (`code`, "
        "`status`, and a `detail` written for a person). A 401 refreshes the token once; network errors and "
        "429/503 answers are retried with backoff **only when safe**: queries always, commands only with an "
        "`Idempotency-Key`.\n\n"
        "`session.stream(...)` returns an `EventStream`: iterate it to get `StoredEvent`s in order; it "
        "reconnects and resumes from the last position, and `on_checkpoint` lets a reactor save its place. "
        "Other calls: `events` (paging), `page` (a module page), `info`, `me`, `settings`.",
    ),
    Slide(
        title="Members and identity",
        render=members_slide,
        steps=3,
        notes="**Identity** comes from one OIDC identity provider shared by the orgs: a person is "
        "`<issuer>|<subject>`, the same in every org. People sign in from the desktop with PKCE; the org "
        "verifies their tokens. There are no org API tokens.\n\n"
        "**Membership** is the org's own: an admin invites a person by email (`org.Member.invite`, the admin "
        "UI's Members page, or `tgzr.orgs.org members invite`); their first sign-in activates them. An org can "
        "instead switch on **open membership** (`org.Membership.set_policy {open, groups}`, V3-D38): any person "
        "of the issuer with a verified email becomes a member in the policy's groups, through the same events. "
        "That is for service and community orgs. Suspending or removing a member ends their access at once, "
        "and their open SSE streams receive `tgzr.access_revoked`.\n\n"
        "There are no roles (V3-D84): what anyone may do comes from **relations**. **Groups** are stored "
        "relation tuples and nest (`group:layout#member@user:...`); invitations and the join policy carry "
        "groups, written when the member is activated. On `org:self`, `admin` grants everything, `member` "
        "what modules bind to members, and modules declare their own relations, named `<module>:<name>` "
        "(`storage:manager`, `directory:editor`, `org:members_manager`). The default seed "
        "(`TGZR_ORG_ACCESS_SEED`, each tuple written once) is `org:self#member@*` and "
        "`org:self#admin@group:admins#member`. Admins review every relation and permission on the admin UI's "
        "Access page; `/me` lists the caller's groups and relations.\n\n"
        "**Services** (reactors, integrations) are principals holding credentials the org issues "
        "(V3-D55), granted relations like a member (`org:self#reactor@service:<client id>`); chapter 6 covers "
        "them. In module code, `ctx.member_id` names the calling member, "
        "and `ctx.module.member_names`, `active_members` and `group_members` answer questions about people.",
    ),
    Slide(
        title="The entity tree and its relations",
        render=entity_tree,
        steps=5,
        notes="The built-in `entities` module keeps the org's **tree of typed entities** (V3-D15). Types are "
        "data (`entities.EntityType.define {name, title, icon, allowed_parents, attributes_schema, "
        "code_pattern}`): the minimal template seeds `project` and `task` (V3-D36), and admins add `episode`, "
        "`shot`, `asset` for their studio. Entities are created, renamed, moved, archived with "
        "`entities.Entity.*` commands; the org refuses a parent the type does not allow, a code that does not "
        "match its pattern, or attributes that do not match the schema. Modules add their own state to a type "
        "with an extension aggregate.\n\n"
        "**Access** is relation based (V3-D16, the Zanzibar model): a **tuple** `object#relation@subject` says a "
        "subject holds a relation on an object. Subjects are users, services, usersets such as "
        "`group:compositors#member`, or a linked org `org:link:<id>`. On entities, `owner` < `manager` < "
        "`editor` < `contributor` < `viewer`, each including the one before, and every relation but `owner` is "
        "inherited from the parent. There are **no deny tuples**: narrow access by granting lower in the tree.\n\n"
        "A module **binds** each permission to relations (`tasks:write` to `contributor` on `entity`). The "
        "**closure index** (V3-D17) is a projection kept in the same transaction as the tree, so a check is one "
        "indexed query.",
    ),
    Slide(
        title="Checking access: on= and visible rows",
        render=access_slide,
        steps=2,
        notes="`Module(permissions=...)` **binds** each permission to the relations that grant it, per object "
        "type: `tasks:read` is granted by `viewer` on an entity or `member` on the org; `tasks:write` by "
        "`contributor` on an entity or `admin` on the org. An org admin can override a binding "
        "(`access.Binding.set`, back with `reset`); `org:self#admin` grants everything. Otherwise the relations on "
        "the object decide, for everyone: being an org member grants only what is bound to `member`.\n\n"
        "Commands: the bus checks the declared permission on the object `on=` names, a string or a callable "
        "`(ctx, payload, aggregate_id) -> str` that must not load anything. `entity_on` checks on "
        "`entity:<aggregate id>`; a creating command checks on its parent entity.\n\n"
        "Queries over many entities filter rows with `ctx.visible(col, permission)`: a WHERE clause with "
        "one indexed probe of the closure per row (org admins see every row). Declare "
        '`projections=(..., "entities.tree")` when you join the tree. The event stream applies the same rule '
        "through each aggregate's `access_object()`: a member of shot A never receives shot B's events.\n\n"
        'A refusal answers `403 permission_denied` with a `detail` for a person: "tasks:write is needed on '
        'entity:8c0e: it is granted by contributor on entity". UIs ask first (`access.check`) or try and show '
        "the refusal; `access.who {object}` lists who holds what, direct and inherited.",
    ),
    Slide(
        title="Settings, attention, messages",
        render=settings_slide,
        steps=3,
        notes="**Settings** (V3-D49, the built-in `settings` module): a module declares a settings key whose "
        'model lives in its contract (`SettingsKeyRef[ProjectSettings]("acme.project")`, every field with a '
        "default) and registers it with `Module(settings=[SettingsKey(...)])`. Values are set on the org root "
        "or on any entity (`settings.Value.set {entity_id, key, values}`, `unset` to give fields back). The "
        "**fold** starts from the model's defaults, then the org root, each ancestor from the root down, then "
        "the entity: per top-level field the closest level wins (dicts are replaced, not merged). "
        "`settings.effective` answers the values and where each comes from; `settings.levels` the raw values "
        "per level, for editors. Clients read them typed: `session.settings(ref, entity_id)`, "
        "`app.context.settings(ref)` in a NiceApp. Settings evolve additively and hold no secrets.\n\n"
        "**Attention**: `Module(attention=fn)` (or `module.attention = fn`) counts what needs the caller from "
        "the module's own tables (tasks: open tasks assigned to them; messages: unread messages). The built-in "
        "`org.attention` query sums them, and the desktop shows the total as the badge of the org card.\n\n"
        "**Messages** (V3-D45, `tgzr.orgs.modules.messages`): `messages.Message.send` creates a message, a "
        "reaction delivers one `messages.Delivery` per recipient, readable by that member only "
        "(`OWNER_READABLE`), with read receipts, categories and archive. The module deploys its app, "
        "`tgzr.edge.nice_apps.messages`, through `edge_requirements`.",
    ),
    Slide(
        title="Org links: one org acts in another",
        render=links_slide,
        steps=4,
        notes="Links connect **orgs**, never people (V3-D25, V3-D38). Both orgs must use the same OIDC issuer, "
        "to know people the same way. An org itself has no account there: it **is its public address** "
        "(`PUBLIC_URL`) and signs its calls with its own key (V3-D90).\n\n"
        "1. An admin of the requesting org sends `POST /links {target_url, connections}` (or uses the admin "
        "UI's Links page). The org records `links.Link.Requested` and calls the target's "
        "`POST /links/requests` with its own org token. The target checks the signature with the key it "
        "reads at the requester's address. When that org cannot be reached, its admin asks **with a code**: "
        "the key comes with the request, and the target's admin types the code the other admin tells them.\n"
        "2. The target's admin accepts (`POST /links/{id}/accept {relations, connections}`) or refuses; an "
        "auto-accept policy (`links.Policy.set {auto_accept, default_grants}`) can accept at once.\n"
        "3. The target tells the requester, which asks it what was granted and records "
        "`links.Link.Established` (an org linked with a code cannot be told: it asks by itself). Two orgs have at most one established link.\n"
        "4. From then on, the requesting org's token resolves in the target to a principal of kind `link`, "
        "whose only subject is `org:link:<id>`: it can do exactly what the granted tuples allow, checked like "
        "anyone else's calls. `POST /links/{id}/revoke`, from either side, removes the tuples and the service "
        "connections in one transaction: the linked org is refused at once.",
    ),
    Slide(
        title="Working on a project with another org",
        render=collaboration,
        steps=3,
        notes="How two organizations work on one project today, with what is built.\n\n"
        "**The org acts as an org.** The vendor org accepts the studio org's link with grants such as "
        "`contributor` on one project entity. Calls the studio org signs then act in that "
        "project, and only there; their events record the studio org as actor. When it acts for a person, the linked org names them by `<issuer>|<subject>`, "
        "trusted for org-level actions only.\n\n"
        "**People work as themselves.** A person is never linked (V3-D38): an org invites a partner's artist by "
        "email, and they are an ordinary member, in groups, with relations on the entities they work on, "
        "removed at once when the contract ends.\n\n"
        "**Service connections**: a link can let an app of the requesting org get the target org's token for "
        "its user, through the agent's token broker. The desktop signs the user in to that org right after their "
        "own, in the same browser tab.\n\n"
        "**Publisher policy** (V3-D26): linking never implies trusting the partner's packages. The managing org "
        "of a home (`tgzr managed-by`) says which indexes its desktops accept; a build needing another one is "
        "refused, naming the org, the publisher and the index.",
    ),
]

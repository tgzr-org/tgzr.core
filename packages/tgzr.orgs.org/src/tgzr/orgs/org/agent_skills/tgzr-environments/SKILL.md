---
name: tgzr-environments
description: Per-entity Python environments in a tgzr org and on the desktop - environment specs (EnvSpec, ReqOp add/override/constrain/remove) on projects, shots and tasks, inheritance down the entity tree, locks resolved by the org (compile_lock, lock hash, spec hash, explain), module contributions (Module(environment_requirements=fn)), and the local agent that builds environments by lock hash and runs tools in an entity's context (tgzr run, tgzr python, tgzr envs). Use when adding package requirements to an entity, writing a module that contributes requirements, debugging "why is this package here?", running a script in a context, or working on the agent's environment store, GC or token broker.
---

# Environments: from an entity's requirements to a running process

Three pieces (V3-D18 to V3-D22):

1. **Specs** on entities, folded down the tree (the org's built-in `environments` module).
2. **Locks** the org resolves for a target, immutable and sticky.
3. **The agent** (`tgzr.edge.agent`) builds an environment per lock hash and runs tools in it.

## Profiles

| Profile | Used by | Built as |
|---|---|---|
| `python` | `tgzr run`, REPL, headless tools | venv (uv-managed CPython) |
| `launchers` | the agent's launcher probe (V3-D60): packages whose `tgzr.launchers` entry points find, probe and start DCCs, e.g. `tgzr.dcc.blender`; usually set at the org root, pinnable per show. Nothing by default: without it no DCC opens | venv (the computer's Python) |
| `dcc:<name>` (`dcc:blender`) | DCC sessions | `--target` folder for the DCC's interpreter |
| `farm:<name>` | farm jobs | venv or `--target` |

The org client's UI environment is not a profile: `edge_requirements` answers with
a lock (`lock_hash`, `lock_text`) built the same way.

## Specs

One `EnvSpec` per (entity, profile); every field optional:

```python
from tgzr.orgs.contract.builtins.environments import EnvSpec, ReqOp, SetSpec

spec = EnvSpec(
    interpreter="3.12",
    ops=[ReqOp(op="add", requirement="studio-pipeline>=2,<3"), ReqOp(op="remove", requirement="numpy")],
    env={"STUDIO_MODE": "prod", "OLD_VAR": None},  # None unsets an inherited variable
    indexes=None,  # None: inherit; otherwise a subset of the org's trusted indexes
)
payload = SetSpec(entity_id="<entity id>", profile="python", spec=spec)  # entity_id None: org root
```

Commands: `environments.Spec.set`, `environments.Spec.clear`,
`environments.Lock.refresh {entity_id, profile}` (re-resolve a subtree: the only
way to pick up new package versions). Permission `environments:write` is bound to
`manager` on the entity and `admin` on the org; `environments:read` to `viewer`.

### The fold

Most general to most specific: module contributions, the org root spec, each
ancestor from the project down, the entity's own spec. Per package:

| Op | Effect |
|---|---|
| `add` | add if absent; if present intersect specifiers, unite extras |
| `override` | replace the inherited specifier and extras |
| `constrain` | intersect, never add (passed to uv as a constraint while absent) |
| `remove` | drop (also a module's contribution; `explain` says so) |

`interpreter` and `indexes`: the closest level that sets them wins. `env`: keys
merge, closest wins. The normalized effective spec plus the target is hashed into
the **spec hash**: equal effective specs share one lock.

### Module contributions

```python
from tgzr.orgs.org.modules import EnvContext, Module


def env_requirements(ctx: EnvContext) -> list[str]:
    if ctx.profile == "dcc:blender":
        return ["studio-blender-tools>=1"]
    return []


module = Module(namespace="studio", version="1.0.0", publisher="platform", environment_requirements=env_requirements)
```

The callable gets `profile`, `target`, `dcc_name`, `dcc_version`, `entity_type`
and `entity_path`. Keep it pure and fast: it runs on every resolution.

## Locks

The org resolves with `tgzr.libs.package_management.compile_lock` (`uv pip compile
--generate-hashes` for the target's Python version and platform, against the
spec's trusted indexes). A DCC's **provided** packages are constraints and are
removed from the lock. The header records spec hash, target, indexes, provided and
uv version; the **lock hash** is the sha256 of the normalized text without the
spec-hash and uv-version lines.

- Resolved ahead of time for the known targets (setting `env_targets`, plus
  targets agents asked for in the last 30 days) on `Spec.Changed` and entity
  moves; on demand by the context query (up to `env_resolve_timeout`).
- Sticky: a spec keeps its lock until it changes or someone refreshes.
- Events: `environments.Lock.Resolved` (with the text), `Lock.Failed` (uv's
  message; retried after `env_failed_retry_seconds`), `Lock.Refreshed`.
- `GET /locks/{lock_hash}`: the text, for any authenticated principal.

### Asking for a context

```http
POST /queries {"query": "environments.context",
               "params": {"entity_id": "...", "profile": "python",
                          "target": {"python_version": "3.12", "python_platform": "x86_64-pc-windows-msvc"}}}
```

Answers `spec_hash`, `lock_hash`, `lock_url`, `interpreter`, `env`, `indexes` and
`explain` (for each package, the levels and modules that added, overrode,
constrained or removed it): the "why is this package here?" view.

## The agent

One process per OS user (`tgzr agent`, started on demand), HTTP on 127.0.0.1
behind `tgzr.libs.localserver`'s guard; `<home>/agent/instance.json` holds only
its port and pid. Callers authenticate with a per-process secret
(`TGZR_AGENT_SECRET`, given at spawn) or the per-user secret in the keyring
(`tgzr.agent`).

- **Environment store:** `<home>/envs/<hash[:2]>/<lock_hash>/` with `lock.txt`,
  `build.log`, `venv/` or `site/`, and `env.json` written last. A file lock per
  hash: concurrent requests build once. A failed build keeps its log, shows a
  plain sentence and is retried on the next request. Environments are never
  modified after they are built.
- **Token broker:** the agent owns refresh tokens (keyring, one entry per org)
  and refreshes under one lock per org, across processes. Clients get short-lived
  access tokens from `GET /tokens/{org}`; in a spawned process,
  `tgzr.edge.agent.client.BrokerTokenSource` does it.
- **Run in context:** `tgzr run --org <org> --context <entity> [--profile python] -- <argv>`
  asks the org for the context, ensures the environment, and spawns with
  `TGZR_ORG`, `TGZR_CONTEXT`, `TGZR_PROFILE`, `TGZR_LOCK_HASH`, `TGZR_AGENT_URL`,
  `TGZR_AGENT_SECRET`, `traceparent` and the spec's `env`. Offline, it uses the
  last answer for that context and says so; without one it refuses.
- **The script's context (V3-D54):** `from tgzr.orgs.connect.script import current`
  gives `current.entity` (an `EntityRef`, resolved from the org once),
  `current.session` (an `OrgSession` acting as the member, tokens from the broker),
  `current.lock_hash` and `current.profile`. A tool using it depends on
  `tgzr.orgs.connect`; nothing is added to environments for it.
  `tgzr run --with-services` (also `tgzr python`) sets `TGZR_SERVICES=1`:
  `current.service(Contract)` then resolves the `tgzr.edge.services` packages of the
  environment (V3-D48), the same services NiceApps and DCC plugins use.
- **Entry points and background runs (V3-D52):** `tgzr run --entry package.module:function`
  calls the function instead of a command in the `python` profile (`python -m
  tgzr.orgs.connect.entry`, with `current`; the arguments after `--` are its `sys.argv`),
  or inside the DCC after its plugins load for a `dcc:` profile; `--background` starts the
  DCC without its window. The function returns the exit code (an exception is 1).
  - Every run has a folder `<home>/agent/runs/<id>`: `record.json`, `output.log` (the
    captured output of runs the agent spawns), `result.json` (`TGZR_RUN_RESULT`, written
    by the entry) and `status.json` (`TGZR_RUN_STATUS`: the exit code and end time,
    written by the entry runner itself, so they survive an agent restart).
  - `GET /processes/{id}?wait=<s>` (at most 60) returns the record with `ended_at`,
    `exit_code`, `output` and `result`, as soon as the run ended.
  - The GC removes run folders ended more than 30 days ago (`TGZR_RUN_KEEP_DAYS`) and
    keeps the last 10 MB of longer logs (`TGZR_RUN_LOG_MAX_MB`).
- **Runs by lock hash (farm jobs):** `tgzr run --lock <hash>` runs in that environment, not the
  context's current one (a job runs in the lock it was submitted with); `tgzr envs ensure --org
  <org> --lock <hash>` builds it ahead (a farm task's pre-step); `--env KEY=VALUE` adds variables
  (a task's frames). With `TGZR_JOB_TOKEN` set (a farm worker, no member signed in) the agent
  fetches the lock with the job's token (V3-D33) and chooses a DCC install from the lock's
  `# target:` header, without asking the org; workers use an unmanaged home with approved indexes.
- **GC:** keeps environments in use, pinned (`tgzr envs pin <hash>`), used in the
  last 30 days, or an org client's current/previous/pending UI environment; above
  20 GB removes the least recently used. `tgzr envs list|gc|pin|unpin`.
- **Publisher policy (V3-D26):** before a build, every index the lock names must be
  accepted by the computer's **managing org** (`tgzr managed-by [<org url>|none]`;
  by default the first org added, never guessed among several), or approved by the
  user on an unmanaged computer (`tgzr approve <index url>`). A refusal names the
  org, the publisher and the index. The desktop's Manage view, Publishers tab, shows
  and changes both. A lock installing outside its indexes (`--find-links`, direct
  references) is refused; a lock with no index installs with `--no-index`.

## Testing

- Org side: replace `org.environments.resolver` with a fake returning a
  `LockFile`, so tests do not call uv; mark real resolutions `slow` and `network`.
- Agent side: the agent tests use an in-memory keyring, a fake builder and a fake
  org over HTTP; real uv builds are marked `slow`.

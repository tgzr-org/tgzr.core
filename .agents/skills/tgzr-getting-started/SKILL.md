---
name: tgzr-getting-started
description: Start a new package for the tgzr collaboration platform. Use when someone wants to create a tgzr org module (server-side domain code), a reactor (an external process reacting to org events) or a NiceApp (an app inside the tgzr desktop client), or asks how to begin developing for tgzr or how to test and run their package. Covers choosing the kind of package, creating the uv project with the tgzr package index, installing the version-matched tgzr skills into the project, and the develop, test and run loop. Also says where platform maintainers work instead (the tgzr.core monorepo).
---

# Starting a tgzr package

tgzr is a collaboration platform for organizations. An **org** is a server
with an event-sourced core, extended by **modules**. Members use a desktop
**client** (`tgzr.edge.nice_client`), extended by **apps**. Every tgzr package
is a normal Python package, built with hatchling and managed with uv.

## Who this is for

- **Third-party developers** (your own module, reactor or NiceApp): you keep
  your own uv project, depend on the published `tgzr.core` packages with
  version ranges, and install the tgzr skills with
  `uv run tgzr.tools.devops skills sync`. You never need the `tgzr.core`
  repository. The rest of this skill is for you.
- **Platform maintainers** (the `tgzr.*` packages themselves) work in the
  `tgzr.core` monorepo, a uv workspace with every platform package under
  `packages/`. From its root:

  ```sh
  uv sync --all-packages                              # every package editable in one .venv
  uv run pytest packages/tgzr.libs.nice               # any package's tests, always from the root
  uv run tgzr.tools.devops skills sync --project-dir . # the skills of every package, for agents
  ```

  Packages there name their tgzr siblings without a version and are released
  together from one repository tag (`tgzr-packaging-release`).

## 1. Pick the kind of package

| You want to... | Make a | Runs | Depends on | Declared by |
|---|---|---|---|---|
| add data, rules, commands, queries to the org | **org module** | inside the org process | `tgzr.orgs.contract` (its contract); `tgzr.orgs.org` in the `[org]` extra (its server side) | entry point `tgzr.orgs.modules` |
| automate or integrate from outside the org (glue between modules, external systems) | **reactor** | anywhere, as a service of the org (a credential the org issues) | `tgzr.orgs.reactors.sdk` | a script you run |
| add pages, header items or widgets to the desktop client | **NiceApp** | inside the member's desktop client | nothing at runtime (the client provides it); `tgzr.edge.nice_client` as a dev dependency | entry point `tgzr.edge.nice_client.plugins` |

A feature often needs two of them: a module owns the data and rules, and an
app shows them on the desktop. Apps and reactors call a module through its
**contract**: they depend on the module's base package (without `[org]`). The module also tells the desktops to install
the app (`edge_requirements`).

## 2. Create the project

Name the distribution after your organization, e.g. `acme.tickets`. Do not
use a `tgzr.` name: that prefix belongs to the platform.

```sh
uv init --lib --name acme.tickets acme-tickets
cd acme-tickets
```

Then add the tgzr package index **before** adding tgzr packages. It serves
the tgzr packages, which are not on PyPI. Put this in `pyproject.toml`:

```toml
[[tool.uv.index]]
name = "tgzr"
url = "https://pi.public.tgzr.net/tgzr/beta"
```

Then add the dependencies for your kind of package, plus the devops tools:

```sh
uv add tgzr.orgs.contract                               # org module: the contract
uv add --optional org tgzr.orgs.org                     # org module: the server side ([org] extra)
uv add tgzr.orgs.reactors.sdk                           # reactor
uv add --dev tgzr.edge.nice_client                      # NiceApp (dev only: the client provides it at runtime)
uv add --dev tgzr.tools.devops pytest
```

`uv add` writes a lower bound only. Give each tgzr dependency an upper bound
on the next series, e.g. `tgzr.orgs.contract>=0.302,<0.400`: all `tgzr.core`
packages share one version number, released together, and V3 releases are
numbered `0.3xx` (`tgzr-packaging-release`, "Versions").

## 3. Install the tgzr skills for this project

```sh
uv run tgzr.tools.devops skills sync
```

This copies the skills shipped by every tgzr package in the project's
environment into `.claude/skills/` and `.agents/skills/`. They match the
installed versions, so **run it again after every `uv sync`, `uv add` or
upgrade of a tgzr package**. The sync only touches skills it wrote (listed in
`.tgzr-skills.json` in each folder). Commit those folders with `uv.lock`, so
everyone's agent uses the same skills.

Then read the skill for your kind of package:

| Package | Skill (after the sync) |
|---|---|
| any | `tgzr-overview` (vocabulary, packages), `tgzr-packaging-release` (versions, indexes, publishing) |
| org module | `tgzr-org-module` |
| reactor | `tgzr-org-reactor` |
| NiceApp | `tgzr-nice-app`, and `tgzr-nice-ui` if you add `tgzr.libs.nice` |

If a skill is missing after the sync, the package that ships it is not
installed in the project: add it (e.g. `uv add --dev tgzr.edge.nice_client`)
and sync again.

## 4. Develop, test, run

Two places, each with its own job:

- **Your project** (the uv project above) holds the code and runs the
  **tests**: `uv run pytest`. It has your dev dependencies. Each kind's skill
  shows how to test without a running org or client.
- **A tgzr home** runs your package for real. Use a home of its own for
  development (`--home-dir ~/tgzr_home_dev`, or `TGZR_HOME`), not your daily
  `~/tgzr_home`: a home has one client per org, so a broken checkout would
  break the client you use every day.

| Package | Run it for real with |
|---|---|
| NiceApp | `tgzr --home-dir ~/tgzr_home_dev --org <url> --web --dev-repo .` (client API 3): see `tgzr-nice-app`, "Running it in a real client" |
| org module | an org of your own, with the module installed from its folder: see `tgzr-org-module`, "Trying it on a local org" |
| reactor | `uv run <your script>` from your project, with the client id and secret of a service registered on the org (`tgzr.orgs.org services create`): see `tgzr-org-reactor` |

You sign in to an org with your TGZR id. Use an org you are a member of, or
create your own (`tgzr-org-module`).

## Reference packages

Each kind has a working example to copy from:
- org modules: [tgzr.orgs.modules.tasks](https://github.com/tgzr-org/tgzr.core/tree/main/packages/tgzr.orgs.modules.tasks)
  (`contract.py` + `server.py`; builds on [tgzr.orgs.modules.directory](https://github.com/tgzr-org/tgzr.core/tree/main/packages/tgzr.orgs.modules.directory));
- reactors: [tgzr.orgs.reactors.example](https://github.com/tgzr-org/tgzr.core/tree/main/packages/tgzr.orgs.reactors.example);
- NiceApps: [tgzr.edge.nice_apps.example](https://github.com/tgzr-org/tgzr.core/tree/main/packages/tgzr.edge.nice_apps.example); services between apps: [example_motd](https://github.com/tgzr-org/tgzr.core/tree/main/packages/tgzr.edge.nice_apps.example_motd), [example_motd_emoji](https://github.com/tgzr-org/tgzr.core/tree/main/packages/tgzr.edge.nice_apps.example_motd_emoji), [example_motd_widget](https://github.com/tgzr-org/tgzr.core/tree/main/packages/tgzr.edge.nice_apps.example_motd_widget).

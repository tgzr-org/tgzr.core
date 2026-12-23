# tgzr.tools.devops

Developer tools for the tgzr ecosystem: **agent skills**, so that a coding agent
(Claude Code, Codex, Cursor, ...) understands tgzr when you write an org module, a
reactor or a NiceApp; **hub data** for your packages; and, in the tgzr.core repository,
its **checks** and the **org image** (see the end).

## For developers using tgzr

Once per machine, before you have a project:

```sh
uvx --index-url https://pi.public.tgzr.net/tgzr/beta tgzr.tools.devops skills init
```

This installs the `tgzr-getting-started` skill for your user
(`~/.claude/skills`, `~/.agents/skills`). Ask your agent to create a tgzr
module, reactor or app: the skill tells it how to set up the project.

In a project, after every `uv sync` or upgrade of a tgzr package:

```sh
uv add --dev tgzr.tools.devops        # once
uv run tgzr.tools.devops skills sync
```

Every installed tgzr package ships the skills for its own concepts, so the
skills always match the versions in your `uv.lock`. The sync writes them to
`.claude/skills/` and `.agents/skills/`, and lists them in a
`.tgzr-skills.json` manifest in each folder. On the next sync it:
- replaces them with the current versions;
- removes the skills whose package is gone;
- never touches a skill it did not write;
- refuses to overwrite a synced skill you edited (unless you pass `--force`).

Commit those folders with `uv.lock`.

```sh
uv run tgzr.tools.devops skills list     # installed skills, and what each folder holds
uv run tgzr.tools.devops skills check    # validate the installed skills
```

Options resolve as flag > environment variable > default. Environment
variables use the `TGZR_DEVOPS_` prefix, with `__` between command levels
(`TGZR_DEVOPS_SKILLS__SYNC__PROJECT_DIR`).

## Skills shipped

| Skill | Package |
|---|---|
| `tgzr-getting-started`, `tgzr-overview`, `tgzr-packaging-release` | `tgzr.tools.devops` |
| `tgzr-org-module` | `tgzr.orgs.org` |
| `tgzr-org-reactor` | `tgzr.orgs.reactors.sdk` |
| `tgzr-nice-app` | `tgzr.edge.nice_client` |
| `tgzr-nice-ui` | `tgzr.libs.nice` |

## For tgzr package maintainers

A skill lives in the package that owns its concept, so a concept change and
its skill change go in the same commit and release:

```
src/tgzr/edge/nice_client/agent_skills/__init__.py        # empty: makes it a package
src/tgzr/edge/nice_client/agent_skills/tgzr-nice-app/SKILL.md
```

```toml
[project.entry-points."tgzr.agent_skills"]
nice_client = "tgzr.edge.nice_client.agent_skills"

[dependency-groups]
dev = ["tgzr.tools.devops"]
```

```python
# tests/test_agent_skills.py
from tgzr.tools.devops import check_distribution


def test_agent_skills():
    assert check_distribution("tgzr.edge.nice_client") == {}
```

The check validates the frontmatter (Agent Skills rules: `name` equals the
folder name, `description` up to 1024 characters). Relative links must stay
inside the skill folder, since each skill is copied alone: link other
packages by URL. Every `tgzr` import in a `python` code block must resolve
against the installed code, so renaming an API a skill shows fails the
owner's tests. Mark a block `python no-check` to skip it.

Skill names start with `tgzr-` and must be unique across packages: a clash
is an error at sync time.

## Development

This package lives in `packages/` of the `tgzr.core` monorepo, a uv workspace.
From the repository root:

```bash
uv sync --all-packages                    # every package editable in the root .venv
uv run pytest packages/tgzr.tools.devops
```

Every platform package is released in lockstep from one repository tag
(`vX.Y.Z`); siblings are named without a version in `pyproject.toml` and the
release pins them (the `tgzr-packaging-release` skill).

## Versioning

The version comes from the `tgzr.core` repository's latest git tag (`vX.Y.Z`)
through hatch-vcs, written to `src/tgzr/tools/devops/_version.py` (not committed).

## For tgzr.core maintainers: checks and the org image

GitHub Actions only builds the release artifacts (the executables, the org image); every
other check runs on your machine (V3-D46), from the repository:

```sh
uv run tgzr.tools.devops ci all                      # every check but audit and blender, with a summary
uv run tgzr.tools.devops ci all --slow --blender --audit --keep-going
uv run tgzr.tools.devops ci <check>                  # workspace, lint, types, skills, schemas,
                                                     # contracts, docs, py310, test (--slow), audit, blender
uv run tgzr.tools.devops image build --version X.Y.Z [--latest] [--push]
uv run tgzr.tools.devops image build --local         # the checkout's code: tgzr.orgs.org:dev
uv run tgzr.tools.devops image smoke [--image NAME] [--module-from-index]
```

`ci test` requires PostgreSQL (a local `pgserver`, or `--pg-url`; `--no-require-pg`
skips those variants). `ci blender` downloads Blender 5.3 once into `.tools/blender`, or
uses `--blender-exe`. `image build --version` checks that the version is on the index,
then builds `deploy/Dockerfile` with the release workflow's tags and labels; `--push`
needs `docker login ghcr.io`. `image build --local` builds wheels of `tgzr.orgs.org` and
the workspace packages it needs, then `deploy/docker/Dockerfile.wheels`.

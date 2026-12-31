---
name: tgzr-packaging-release
description: Package, version and publish a tgzr package (org module, reactor or NiceApp), or release the tgzr.core platform packages. Use when editing the pyproject.toml of a tgzr package, setting up hatch-vcs versions from git tags, choosing a version bump or dependency ranges on tgzr packages, building wheels, publishing to a package index, packaging an org module contract-first (the [org] extra, event schemas), making an org trust your packages (trusted publishers), or running tools/release.py in the tgzr.core repository.
---

# Packaging and releasing a tgzr package

There are two kinds of tgzr packages, released differently:

- **Your package** (a third-party module, reactor or NiceApp) lives in its own
  uv project, has its own version and its own tags, and depends on the
  published tgzr packages with version ranges. Most of this skill is about it.
- **The platform packages** (`tgzr.orgs.*`, `tgzr.edge.*`, `tgzr.libs.*`,
  `tgzr.tools.*`) live together in the `tgzr.core` monorepo and are released
  in lockstep: see "Releasing the platform packages" below.

## pyproject.toml

Every tgzr package uses hatchling, with the version taken from git tags by
hatch-vcs:

```toml
[project]
name = "acme.tickets"
dynamic = ["version"]
requires-python = ">=3.12"
dependencies = ["tgzr.orgs.contract>=0.400,<0.500"]   # a module: plus an [org] extra (below)

[build-system]
requires = ["hatchling>=1.27", "hatch-vcs>=0.4"]
build-backend = "hatchling.build"

[tool.hatch.version]
source = "vcs"                      # the latest vX.Y.Z tag
fallback-version = "0.1.0"          # until the first tag

[tool.hatch.build.hooks.vcs]
version-file = "src/acme_tickets/_version.py"   # generated: add it to .gitignore

[tool.uv]
# Without this, uv keeps the old built version after a commit or a tag.
cache-keys = [{ file = "pyproject.toml" }, { git = { commit = true, tags = true } }]

[[tool.uv.index]]
name = "tgzr"
url = "https://pi.public.tgzr.net/tgzr/beta"
```

An **org module** is packaged contract-first: its base install is the
contract only, and the server side needs the `[org]` extra (see
"Org modules: contract-first" below).

Read the version in code from the generated file, never hard-coded:

```python no-check
from ._version import __version__
```

Between tags, builds get a development version (`X.Y.Z.devN+g<hash>`).

## Org modules: contract-first

A module package has two installs (the `tgzr-org-module` skill shows the code):

```toml
[project]
name = "acme.tickets"
dependencies = ["tgzr.orgs.contract>=0.400,<0.500"]       # base install: contract.py only

[project.optional-dependencies]
org = ["tgzr.orgs.org>=0.400,<0.500"]                      # what server.py needs

[project.entry-points."tgzr.orgs.modules"]
tickets = "acme_tickets.server:module"
```

- **The org installs `<name>[org]`** (`tgzr.orgs.org modules install "acme.tickets[org]"`).
  The publisher and `uv.lock` provenance checks apply to the distribution as usual.
- **Clients depend on the base package** (NiceApps, reactors, native app plugins:
  `"acme.tickets>=1.2,<2"`), never on `[org]`. The range a client declares on
  a module package is the **contract version**: a major bump of the module
  is a breaking change of its contract (events, commands, queries, models).
- Put modules you build on in both lists: their base package in
  `dependencies` and `"<module>[org]"` in the `org` extra (as
  `tgzr.orgs.modules.tasks` does with the directory module).
- `contract.py` (and `__init__.py`) must import without the `[org]` extra.
  Test it (the module skill has a test); in the `tgzr.core` monorepo,
  `uv run python tools/check_contracts.py` (`tgzr.tools.devops ci contracts`) imports each
  first-party module's contract in a clean venv with pydantic and
  `tgzr.orgs.contract` only.
- **Event schemas are exported and committed.** After any event change, run
  `uv run tgzr.orgs.org schemas export <pkg>` (with the `[org]` extra installed)
  and commit `src/<pkg>/schemas/events/`; `uv run tgzr.orgs.org schemas check`
  (`tgzr.tools.devops ci schemas`) fails on a missing or stale schema, or an incompatible change without
  a `class_version` bump.

## Versions

Use semantic versions. Compatibility is declared in both directions:
- A module declares the org module API it supports: `Module(org_api=">=3,<4")` (module API 3).
- A NiceApp declares the client API it supports: `NiceApp(..., client_api=">=4,<5")` (client API 4).
- Dependencies on tgzr packages use ranges: a lower bound on the features
  you use and an upper bound on the next series (`tgzr.orgs.org>=0.400,<0.500`).
  Platform releases follow the package index's numbering: V1 `0.1xx`, V2 `0.2xx`,
  V3 `0.3xx`, then `0.4xx` since the fresh start of 0.400 (V3-D39). Every platform package shares one version number, so the
  same range works for each tgzr package you depend on.
- The module API and client API versions above are separate from package
  versions: they change only when that contract changes, so a new platform
  release does not by itself break your `org_api` or `client_api` range.

**A module's events are public API.** Adding a field with a default is a
minor change. Renaming, removing or retyping a field needs an upcaster or a
new event type, **and a major version bump**. Export and commit the
event schemas before each release (above). A module can mark the
projections to rebuild when upgrading to a version
(`Module(rebuild_on_upgrade=(...))`). Orgs do not support downgrades.

## How it looks in the hub

An app or a branding is listed in the hub (D70), the TGZR desktop's app store.
Its store page comes from a `tgzr_hub_data.toml` next to the package's
`__init__.py` (title, tagline, publisher, icon, screenshots, topics, what it
adds, description, links), each field falling back to the package metadata.
Write one with `uvx tgzr.tools.devops hub-data init`, and before each release
check what users will see:

```sh
uvx tgzr.tools.devops hub-data check     # builds the wheel; exit 1 on a problem
```

## Release

```sh
uv run pytest
uv run tgzr.orgs.org schemas check       # org modules: committed event schemas are current
uvx tgzr.tools.devops hub-data check     # apps and brandings
git tag v1.2.0
uv build --out-dir dist/            # wheel + sdist with version 1.2.0
# upload dist/* to your package index, check it is listed there
git push origin main v1.2.0         # push the tag only after the upload
```

Upload before pushing the tag. Anything that follows the tag (CI, an org
upgrade) then finds the version on the index.

## Making an org trust your packages

An org installs modules only from **trusted publishers**. Each publisher is
tied to one package index, and the org checks in `uv.lock` that every module
came from its publisher's index:

1. Publish to an index you control (any PEP 503 index: devpi, a GitLab or
   GitHub package registry, a private PyPI...).
2. Set `Module(publisher="acme-dev", ...)`.
3. The org's operator adds you:
   `TGZR_ORG_TRUSTED_PUBLISHERS='{"platform": "https://pi.public.tgzr.net/tgzr/beta", "acme-dev": "https://pkgs.acme.example/simple"}'`
4. The operator installs the module with its server extra:
   `tgzr.orgs.org modules install "acme.tickets[org]"`,
   or from the admin UI's Modules page.

NiceApps reach the desktops through a module's `edge_requirements`. The org
resolves them against its trusted indexes, so publish NiceApps to the same
trusted index as the module that declares them.

Modules run inside the org process with full access: there is no sandbox.
Keep your dependencies few and bounded.

## Releasing the platform packages

Platform packages are released in lockstep (V3-D3). **One git tag `vX.Y.Z` on
the `tgzr.core` repository releases every platform package at version
`X.Y.Z`.** Packages are never tagged or released one by one.

In the repository:
- Each package takes its version from the repository's tag: hatch-vcs with
  `raw-options = { root = "../.." }`, the generated `_version.py` not committed,
  and the `cache-keys` above.
- A package names its tgzr siblings **without a version**
  (`dependencies = ["tgzr.libs.package_management"]`); the root
  `[tool.uv.sources]` resolves them to the workspace with one
  `{ workspace = true }` line per member. Never add version floors between
  siblings, in `[org]` extras either (`org = ["tgzr.orgs.org"]`).

`tools/release.py`, run from the repository root:

```sh
uv run python tools/release.py check     # the workspace is consistent (exit 1 on a problem)
uv run python tools/release.py fix       # rewrite the root sources and strip sibling versions
uv run python tools/release.py build --version X.Y.Z --window-programs DIR             # dry run: nothing uploaded
uv run python tools/release.py build --version X.Y.Z --window-programs DIR --publish   # upload with uv publish
uv run python tools/release.py build --version X.Y.Z --no-window-programs              # trial build only
```

`check` verifies the root sources, that siblings carry no version, and each
member's hatch-vcs settings, `version-file`, `cache-keys` and
`requires-python`. `build`:
1. runs `check` and stops on a problem;
2. copies the repository to a temporary folder (`--in-place` pins the checkout
   itself, for a throwaway checkout) and pins every sibling to
   `==X.Y.Z` there, so the working tree is never changed;
3. builds every wheel and sdist with `uv build --all-packages --no-sources`,
   with `SETUPTOOLS_SCM_PRETEND_VERSION=X.Y.Z`, into `dist/` (`--out`), then
   `tgzr.edge.desktop_rust` once per system with its window's program from `DIR`;
4. checks every wheel's `METADATA`: version `X.Y.Z`, every sibling pinned
   `==X.Y.Z`, no path or workspace references, a wheel for every member;
5. uploads to the tgzr index (`--index`, by default
   `https://pi.public.tgzr.net/tgzr/beta`) only with `--publish`.

Push the tag only after the upload succeeded, as for your own packages.

**Checks run on the developer's machine** (V3-D46): GitHub Actions only builds the
release artifacts. In the repository:

```sh
uv run tgzr.tools.devops ci all                    # workspace, lint, types, skills, schemas, contracts, docs, py310, test
uv run tgzr.tools.devops ci all --slow --audit --keep-going
uv run tgzr.tools.devops ci test --slow            # one check: workspace, lint, types, skills, schemas,
                                                   # contracts, docs, py310, test, audit
```

`ci test` requires PostgreSQL (a local `pgserver`, or `--pg-url`; `--no-require-pg`
skips those variants).

**The org image**, the same as the release workflow's, or from the checkout's code:

```sh
uv run tgzr.tools.devops image build --version X.Y.Z [--latest] [--push]   # tgzr.orgs.org X.Y.Z from the index
uv run tgzr.tools.devops image build --local                               # tgzr.orgs.org:dev, wheels built here
uv run tgzr.tools.devops image smoke [--image NAME] [--module-from-index]  # init, module, migrate, run, /health
```

**How a platform release is made** (by hand, not by CI):
1. `git tag -a v<version>` on the release commit (versions follow the index:
   `0.4xx`, for example `0.400`).
2. Take the Rust window's programs from the `desktop window` workflow's run on
   the last commit that changed `packages/tgzr.edge.desktop_rust/rust`
   (`gh run download <run> --dir <programs>`; it must have passed), then
   `uv run python tools/release.py build --version <version> --window-programs <programs> --out <dir>`.
3. Upload the wheels with twine to `https://pi.public.tgzr.net/tgzr/beta/`
   (https; the password from the owner's token file through `TWINE_PASSWORD`,
   never on the command line).
4. Third-party dependencies come from `pypi/allowed`, which `tgzr/beta`
   inherits: a dependency missing there (for Linux and Windows, Python 3.12
   to 3.14) is downloaded from PyPI and uploaded to
   `https://pi.public.tgzr.net/pypi/allowed/`.
5. Push the tag, then publish a GitHub release on it: the `executables`
   workflow builds the Linux and Windows `tgzr` executables, one per window, and attaches them,
   and the `image` workflow pushes `ghcr.io/tgzr-org/tgzr-org:<version>` and
   `:latest` (`image build --version <version> --latest --push` does the same here).

## Tests for your skills

If your package ships agent skills for other developers (a module others
build on), declare them like the tgzr packages do and test them:

```toml
[project.entry-points."tgzr.agent_skills"]
acme_tickets = "acme_tickets.agent_skills"    # a package folder with one sub-folder per skill
```

```python
from tgzr.tools.devops import check_distribution


def test_agent_skills():
    assert check_distribution("acme.tickets") == {}
```

`check_distribution` checks each skill's frontmatter and links. It also
checks that every `tgzr` import in its `python` code blocks resolves against
the installed code. Mark a block `python no-check` to skip it.

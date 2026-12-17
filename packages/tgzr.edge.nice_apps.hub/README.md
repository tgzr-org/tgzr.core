# tgzr.edge.nice_apps.hub

The **hub**: find and install apps for the TGZR desktop (`tgzr.edge.nice_client`),
like an app store (spec D70).

- **Every card shows its kind** (App, Look and feel, Org module, Reactor).
- **Services** (V3-D43): an app's page lists the client services it provides and needs,
  linked to the apps that use them, provide them too, or provide what it needs.
- **Org modules and reactors** (V3-D42) are listed with the apps, never
  installed from the hub: a module's page says whether your org has it (and its module
  version) and gives the requirement for your admin; a reactor's page gives the command
  that runs it. A **type filter** (apps, look and feel, org modules, reactors) is on
  Discover and the topic, publisher and source pages; the choice follows you from page to
  page until the client restarts (it is not saved).
- **Discover:** featured apps, topics, new and updated, everything, a search box;
  **Browse by publisher** and **Browse by source** (the package index an app comes
  from, e.g. `andartech/beta`) when there is more than one. An app's publisher
  links to its other apps.
- **An app's page:** its icon, publisher, screenshots, what it adds, its description,
  links (website, documentation, help, report a problem, community, what's new) and
  one button: **Get**, **Open**, **Update** or **Remove**. Versions, licence and
  source are under *Details*.
- **Installed:** your apps (with their updates) and the ones provided for you.
- **Preferences:** **Clear cache** (more options later).
- Widgets for a home screen: **New apps** and **App updates**.

The words are the user's: "apps", never "packages"; uv's errors become plain
sentences, with uv's text under *Details*.

## Where the apps come from

The hub reads the package indexes the client installs from (the org's, then the
client's), through `tgzr.libs.package_management.catalog`: it lists the
**products** of each index (distributions with an app or a branding entry point;
libraries are not shown), reads each new release's wheel once (no code runs) and
keeps the result in `<home>/cache/hub`. The cache is shown at once and offline, and
refreshed in the background every 15 minutes. A release is read once: when it was
read wrong (an older hub refusing hub data fields it did not know yet), Preferences →
**Clear cache** makes the hub read everything again (`Catalog.clear()`). Nothing else is fetched: no homepage,
favicon or remote image.

Installing goes through the client's `PackageInstaller` service (client API 2.6):
the package is added to your packages, the next venv is built and checked, and you
restart. A failed install changes nothing. An org's plugins and the client itself
show as "Provided by your organization" / "Part of TGZR" and cannot be removed.

## Making your package look good in the hub

Put a `tgzr_hub_data.toml` next to your package's `__init__.py` (it is shipped in
the wheel). Every field is optional; a wrong key or topic is an error:

```toml
title = "Notes"                                  # default: the README's first header, else the name
tagline = "Write it down, find it again"         # default: the summary (pyproject description)
publisher = "Acme"                               # default: the author or maintainer
icon = "hub_assets/icon.png"                     # square; png, jpg, webp, svg or gif; 512 KB max
screenshots = ["hub_assets/main.png"]            # 4 MB max each
topics = ["productivity"]                        # see TOPICS below; default: other
provides = ["A notes page", "A 'Latest notes' widget"]
description = "Markdown shown under About."      # or description_file = "HUB.md"
# deprecated = "Replaced by Notes 2: install it instead"   # set when it should no longer be
#                                                # installed: why, and what instead
                                                 # default: the README, or its part between
                                                 # <!-- hub:start --> and <!-- hub:end -->
[links]                                          # default: project_urls with known labels
website = "https://acme.example"
documentation = "https://acme.example/docs"
help = "https://acme.example/help"
report_problem = "https://acme.example/issues"
community = "https://forum.acme.example"
changelog = "https://acme.example/changes"
```

A **deprecated** package shows a "Deprecated" badge (its text in a tooltip) on its card, the
text on its page, and is never featured. A hub up to 0.333 does not know the field and reports
a hub data problem for the package: it then shows without its hub data.

Topics: `communication`, `planning`, `review`, `assets`, `production`, `rendering`,
`productivity`, `customization`, `developer`, `examples`, `other`.

`tgzr.tools.devops hub-data check` shows what the hub will show, with every
fallback, and the problems.

## Development

From the development workspace (`../../workspace_dev`):

```bash
../../workspace_dev/.venv/bin/python -m pytest
```

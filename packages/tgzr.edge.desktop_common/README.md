# tgzr.edge.desktop_common

What every TGZR desktop window shares (V3-D21). A window is a package of its own, and a computer
needs one of them:

| Package | Window | Command |
|---|---|---|
| `tgzr.edge.desktop_qt` | Qt, with its own web engine | `tgzr` |
| `tgzr.edge.desktop_rust` | a small Rust program, with the system's web engine | `tgzr-rust` |

Both use the same home, the same agent and the same org clients (`tgzr.edge.nice_client`): orgs
and apps cannot tell them apart. One desktop is open per home, whatever its window.

This package holds the command line, `tgzr://` links (`deeplink`, `scheme`), the default org of a
new home (`directory`), one desktop per home (`one_desktop`) and the start-up hooks (`startup`).
It has no user interface and depends on no toolkit.

```
tgzr                          # open the desktop on the last org
tgzr --org https://acme.tgzr.net
tgzr --org Acme                # an org of the home, by its name
tgzr --single --org URL       # one org, no rail
tgzr --headless               # the agent only
tgzr --reload --dev-repo .    # development: clients restart when their code changes ("reload mode")
tgzr --web --reload           # development: the same, clients in browser tabs
tgzr --home-dir ~/tgzr_dev --dev-repo .   # development: clients run the repository's code
tgzr tgzr://acme.tgzr.net/context/<entity id>
tgzr tgzr://acme.tgzr.net?window=new   # any link: the org in its own window
tgzr envs|signin|signout|agent|reactors ...   # tgzr.edge.agent commands
tgzr self update              # the PyApp executable updates itself
```

The `tgzr://` scheme is registered by the installer; `python -m tgzr.edge.desktop_common.scheme <window package>`
prints (or, with `--register` before the package, writes for the current user) the registration.

The executable is built with PyApp: see `packaging/pyapp/` at the repository root. It installs
the launcher `tgzr.edge.bootstrap`, which installs this package behind a splash on the first run.
`tgzr --help` lists the options and the commands; `tgzr <command> --help` a command's options.

**A new home's first org.** When `tgzr` creates a home and no org is given (no `--org`, no
link), it adds the default org of the TGZR org directory (`https://directory.public.tgzr.net`,
`GET /v1/default-org`, served by tgzr.www.directory). It reads the directory once; the answer
may be "no default org", and then the home starts without one. If the directory cannot be
read, the window says so in a dialog over Manage's "Add an org", and `--headless` and `--web`
print the error and exit with 1. In both cases the next start tries again.
`TGZR_ORG_DIRECTORY` names another directory (development, tests).

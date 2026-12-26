# tgzr.edge.desktop

The TGZR desktop (V3-D21): the `tgzr` command and one window for all your orgs.

- **Org rail**: one icon per org of the home, with its attention badge; click to show
  the org's client, middle-click (or right-click > Pop out) to open it in its own window.
- **Manage view** (the gear): connections, environments, agent status, warm clients.
- Each org's client is a separate process started by the agent (`tgzr.edge.agent`)
  from the org's UI environment, shown in a Qt WebEngine view with its own profile
  (cookies isolated per org). A view only loads its client's origin; other links open
  in the system browser.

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

The `tgzr://` scheme is registered by the installer; `python -m tgzr.edge.desktop.scheme`
prints (or, with `--register`, writes for the current user) the registration.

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

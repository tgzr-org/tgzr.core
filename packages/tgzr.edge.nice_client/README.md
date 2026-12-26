# tgzr.edge.nice_client

The TGZR org client: one org's NiceGUI UI and its NiceApps, **client API 4**.
The local agent (`tgzr.edge.agent`) starts one client per org, in the org's
UI environment (a lock-hash environment), and the TGZR desktop shows it.

- **Talking to the org:** `app.context.session` is an `OrgSession`
  (`tgzr.orgs.connect`) whose tokens come from the agent's broker.
- **Context:** the header's picker sets the current entity
  (`app.context.entity`, `@app.on_context_change`), kept in the
  `manage/context` user document.
- **Host service:** notifications, the rail badge, links, file pickers
  (`tgzr.edge.nice_client.host`), per window mode: desktop, browser, headless.
- **Agent:** `app.context.agent`: `environments()`, `processes()`, `process(run_id)`, `connection(org_url, app=...)`.
- **User documents** sync with the org and get live pushes over SSE.
- **Manage app:** Overview, Context, Modules (module pages through remote_ui,
  queries and commands with pydantic_ui forms), Environments, Access,
  Plugins, Packages (your overlay), Updates, Settings, themes.

```sh
python -m tgzr.edge.nice_client --window none      # for the desktop (started by the agent)
python -m tgzr.edge.nice_client --window browser --reload   # development
python -m tgzr.edge.nice_client --no-ui            # services only
python -m tgzr.edge.nice_client --check            # JSON report of the client and its plugins
```

The launch and ready protocol with the agent is
`packages/tgzr.edge.agent/CLIENT_PROTOCOL.md`. Writing an app: the
`tgzr-nice-app` skill shipped in this package.

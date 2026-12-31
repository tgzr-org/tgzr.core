# tgzr.edge.desktop_qt

The TGZR desktop with a Qt window (V3-D21): the `tgzr` command and one window for all your orgs.

- **Org rail**: one icon per org of the home, with its attention badge; click to show
  the org's client, middle-click (or right-click > Pop out) to open it in its own window.
- **Manage view** (the gear): connections, environments, agent status, warm clients.
- Each org's client is a separate process started by the agent (`tgzr.edge.agent`)
  from the org's UI environment, shown in a Qt WebEngine view with its own profile
  (cookies isolated per org). A view only loads its client's origin; other links open
  in the system browser.

The command line, `tgzr://` links and the default org are those of `tgzr.edge.desktop_common`: see
its README. The other window is `tgzr.edge.desktop_rust`: lighter to download, but it needs the
system's web engine, which Rocky and RHEL 8 and 9 do not have.

Until 0.401.6 this package was named `tgzr.edge.desktop`.

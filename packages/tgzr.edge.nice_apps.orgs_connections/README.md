# tgzr.edge.nice_apps.orgs_connections

A NiceApp (client API 3) listing the orgs of your TGZR home: open one (in the
TGZR desktop's window, a new window or the browser), stop its client, sign in
or out, add a new org. Every action is a call to the local agent
(`GET /clients`, `POST /clients/{org}/start|stop`, `POST /signin|signout`) or a
link opened through the Host service (`tgzr://<org>` in the desktop).

It is for the cases without the desktop's org rail: `tgzr --single` and
`tgzr --web`. See the `tgzr-orgs-connections` skill shipped in this package.

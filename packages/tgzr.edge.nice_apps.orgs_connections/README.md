# tgzr.edge.nice_apps.orgs_connections

A NiceApp (client API 3) listing the orgs of your TGZR home: open one, stop
its client, sign in or out, add a new org. Every action is a call to the
local agent (`GET /clients`, `POST /clients/{org}/start|stop`,
`POST /signin|signout`); the link of an opened org goes through the Host
service.

It is for the cases without the desktop's org rail: `tgzr --single` and
`tgzr --web`. See the `tgzr-orgs-connections` skill shipped in this package.

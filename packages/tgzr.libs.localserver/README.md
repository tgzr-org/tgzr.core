# tgzr.libs.localserver

The one implementation (V3-D29) of what every local server on `127.0.0.1` needs:

- `guard`: the local access guard, ASGI middleware. Host allowlist, one-time launch tokens swapped for an `HttpOnly`/`SameSite=Strict` cookie, bearer secrets (per-process secrets and the per-user secret), `frame-ancestors`.
- `user_secret`: the per-user secret of the `tgzr` command line, in the OS keyring entry `tgzr.agent`.
- `reloader`: the `--reload` development supervisor.
- `stop_notice`: pages that stop reconnecting once their server stopped (needs NiceGUI when used).

See `identity.md` ("The local access guard") in the V3 design.

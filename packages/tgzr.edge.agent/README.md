# tgzr.edge.agent

The local agent, one per OS user session (V3-D14, V3-D20, V3-D22):

- builds environments by lock hash in `<home>/envs` (venvs, and `--target` folders for embedded interpreters), checks the publisher policy, passes private index credentials;
- runs tools in an entity's context (`tgzr run`, `tgzr python`), with offline contexts;
- brokers tokens: the only owner of refresh tokens, one refresh per org across processes;
- keeps UI environments (current, previous, failing) per org; a background build that fails is recorded with uv's cause (shown on the client's Updates page) and tried again after 15 minutes;
- serves a local API on `127.0.0.1` behind `tgzr.libs.localserver`'s guard; `<home>/agent/instance.json` holds the port and pid only.

```sh
tgzr agent                                   # run it (started on demand otherwise)
tgzr signin --org https://org.example
tgzr run --org https://org.example --context <entity> -- python -c "import os; print(os.environ["TGZR_LOCK_HASH"])"
tgzr python --org https://org.example --context <entity>
tgzr envs list | gc | pin <hash> | unpin <hash>
```

The `tgzr` command belongs to `tgzr.edge.desktop`, which hands the agent sub-commands to `tgzr.edge.agent.cli` (`tgzr-agent` stays here). Managed org clients (`/clients`, warm budget, badges): see [CLIENT_PROTOCOL.md](CLIENT_PROTOCOL.md).

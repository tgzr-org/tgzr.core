# tgzr.farm.deadline

The Deadline adapter for tgzr farm jobs (headless-and-farm.md, V3-D27).

- **Submit** (`tgzr.farm.deadline.submit.submit(session, job_id, DeadlineWebService(url))`): after
  `jobs.submit_job`, the submitter sends the job to Deadline as a **CommandLine** job running
  `tgzr run --org ... --context ... --profile ... --lock <hash> [--background] [--entry ...] -- [file]`
  on a worker, with the job's token in its environment (`TGZR_JOB_TOKEN`, V3-D33). Deadline's id is
  recorded on the job (`external_id`).
- **The TGZR event plugin** (`tgzr-deadline install-plugin <repository>`): reports each tgzr job's
  start (a new attempt each time), heartbeats (house cleaning), completion and failure to the org,
  with the job's token. Its logic (`events.py`) uses the standard library only: it runs in
  Deadline's Python.
- **Workers** run an agent (`tgzr --headless`) on an unmanaged home whose package indexes are approved
  (`tgzr managed-by none`, `tgzr approve <index>`): the agent fetches the job's lock with its token and
  builds the environment by lock hash; a DCC install is chosen from the lock's header.

Checked against a fake Deadline (Web Service and event objects); a run on a real Deadline repository
is still to be done.

# tgzr.edge.nice_apps.processes

**Processes**, an app of [tgzr.edge.nice_client](../tgzr.edge.nice_client) (V3-D61): the runs
the agent started for this client's org (native apps from
[Native Apps](../tgzr.edge.nice_apps.native_apps), `tgzr run` scripts, batch entries), running or ended.

The page is split in two and fills the window: it never scrolls, the list and the output do
(the left drawer starts hidden: the list needs the width).

- **The runs**, on the left, newest first (**Current only**: the current entity's runs, following
  the context picked in the header), from the agent (`GET /processes?org=...&history=1`):
  an org client only sees its own org's runs. Each reads "<what> in <entity path>"; its icon
  tells whether the run is running, finished, failed (an exit code other than 0) or was
  stopped (its shape), and is drawn in the info color when the run has editable packages; its
  tooltip gives the start, the duration and the editable packages.
- **The selected run**, on the right: its title, "<what> in" and its entity as a dropdown: a
  button with the type's icon and the path, the `processes.entity` actions in its menu (the
  Entity Browser's Show in Entity Browser; "No actions" when none applies). An entity that
  cannot be read: the same button in the warning color, its menu saying it cannot be found.
  Then its facts (state, start, duration, command, the entry and what it wrote to its result
  file, editable packages, process), **Stop**, the
  actions of the `processes.process` context, then its **output**
  (`output.log`), read from the agent by offset and followed while it runs. The title stays;
  below it, everything scrolls together.
- **Preferences** (`/apps/processes/preferences`, a user document kept for each member in the org):
  **Wrap lines** wraps long output lines.
- **Stop:** after a confirmation, the agent ends the run and the processes it started
  (`POST /processes/{id}/terminate`: asked to stop, killed after a few seconds).

## Actions (V3-D58)

Other packages add actions to `processes.entity` (a menu, item: the run's entity, an
`EntityRef`) and to `processes.process` (a toolbar above the output). Its item is a
`tgzr.edge.nice_apps.processes.runs.Run` (no NiceGUI: `id`, `entity_id`, `argv`, `label`,
`pid`, `started_at`, `ended_at`, `exit_code`, `alive`, `status`, `entry`, `output` and
`result`, the output and result files; `result_text()` reads the result).

```python
from tgzr.edge.nice_apps.processes.runs import Run


@action("open_log", title="Open the log", icon="description", contexts=["processes.process"], item=Run)
def open_log(ctx: ActionCtx) -> None:
    run: Run = ctx.item
```

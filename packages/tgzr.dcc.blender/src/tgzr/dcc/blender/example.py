"""The reference Blender plugin (dcc.md "First plugin"), like the example NiceApp.

Disabled unless the org's spec adds it: ``tgzr.dcc.blender[example]`` in the
``dcc:blender`` spec's requirements and ``TGZR_DCC_PLUGINS=example`` in its
``env``. It shows:

* the context's tasks (``tasks.board`` through the ``tasks`` contract);
* a **Mark done** command (``tasks.Assignment.complete``, with an idempotency key);
* **Submit render**: creates a ``jobs`` job (headless-and-farm.md) when the org
  has the jobs module, and says so otherwise;
* :func:`batch_info`, a reference entry point for background runs (V3-D52)::

      tgzr run --org ORG --context SH010 --profile dcc:blender --background \
          --entry tgzr.dcc.blender.example:batch_info -- sh010.blend

Every call goes through module contracts with ``ctx.session``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .plugin import BlenderContext, BlenderPlugin

__all__ = ["ExamplePlugin", "batch_info", "context_tasks", "mark_done", "render", "submit_render"]


def context_tasks(ctx: BlenderContext) -> list[Any]:
    from tgzr.orgs.modules.tasks import contract as tasks

    return list(ctx.session.query(tasks.board, {"parent_id": ctx.entity.id, "include_done": False}))


def mark_done(ctx: BlenderContext, task_id: str) -> None:
    from tgzr.orgs.connect import idempotency_key_for
    from tgzr.orgs.modules.tasks import contract as tasks

    ctx.session.command(
        tasks.complete_task, {}, aggregate_id=task_id, idempotency_key=idempotency_key_for("complete", task_id)
    )


def submit_render(ctx: BlenderContext, blend_file: str, frames: str = "1", farm: str = "local") -> str:
    """Submit a ``jobs`` job rendering ``blend_file`` in this session's environment
    (its lock hash: the farm node runs the same plugins); returns the job id. The
    node runs :func:`render` (a V3-D52 entry point) in Blender, in background."""
    try:
        from tgzr.orgs.modules.jobs import contract as jobs  # pyright: ignore[reportMissingImports]
    except ImportError as e:
        raise RuntimeError("the jobs module's contract is not in this environment: nothing was submitted") from e
    from tgzr.orgs.connect import idempotency_key_for

    result = ctx.session.command(
        jobs.submit_job,
        jobs.SubmitJob(
            entity_id=ctx.entity.id,
            farm=farm,
            job_type="blender.render",
            profile=ctx.profile or "dcc:blender",
            lock_hash=ctx.lock_hash,
            entry="tgzr.dcc.blender.example:render",
            params={"file": blend_file, "frames": frames},
            title=f"Render {Path(blend_file).name} {frames}",
        ),
        idempotency_key=idempotency_key_for("render", ctx.entity.id, blend_file, frames),
    )
    return str(getattr(result, "aggregate_id", "") or "")


def render(runtime: Any) -> int:
    """The farm side of :func:`submit_render` (an entry point): renders the frames of
    the open file (``TGZR_JOB_FRAMES``, default the scene's range) to ``TGZR_JOB_OUTPUT``."""
    import os

    import bpy  # pyright: ignore[reportMissingImports]

    scene = bpy.context.scene
    frames = os.environ.get("TGZR_JOB_FRAMES", "")
    if frames:
        first, _, last = frames.partition("-")
        scene.frame_start, scene.frame_end = int(first), int(last or first)
    output = os.environ.get("TGZR_JOB_OUTPUT")
    if output:
        scene.render.filepath = output
    bpy.ops.render.render(animation=True)
    return 0


class ExamplePlugin(BlenderPlugin):
    name = "example"
    default_enabled = False

    def register(self, ctx: BlenderContext) -> None:  # type: ignore[override]
        import bpy  # pyright: ignore[reportMissingImports]

        class TGZR_OT_example_tasks(bpy.types.Operator):
            """List the open tasks under this context"""

            bl_idname = "tgzr.example_tasks"
            bl_label = "Context tasks"

            def execute(self, context: Any) -> set[str]:
                try:
                    rows = context_tasks(ctx)
                except Exception as e:  # noqa: BLE001
                    self.report({"ERROR"}, f"Could not read the tasks: {e}")
                    return {"CANCELLED"}
                if not rows:
                    self.report({"INFO"}, "No open task under this context")
                for row in rows:
                    who = row.assignee_name or "unassigned"
                    self.report({"INFO"}, f"{row.code} {row.name} ({who}) id={row.id}")
                return {"FINISHED"}

        class TGZR_OT_example_mark_done(bpy.types.Operator):
            """Mark a task done"""

            bl_idname = "tgzr.example_mark_done"
            bl_label = "Mark done..."

            task_id: bpy.props.StringProperty(name="Task id")  # type: ignore[valid-type]

            def invoke(self, context: Any, event: Any) -> set[str]:
                return context.window_manager.invoke_props_dialog(self)

            def execute(self, context: Any) -> set[str]:
                try:
                    mark_done(ctx, self.task_id)
                except Exception as e:  # noqa: BLE001
                    self.report({"ERROR"}, f"Mark done failed: {e}")
                    return {"CANCELLED"}
                self.report({"INFO"}, "Done")
                return {"FINISHED"}

        class TGZR_OT_example_submit_render(bpy.types.Operator):
            """Render this file on the farm"""

            bl_idname = "tgzr.example_submit_render"
            bl_label = "Submit render"

            def execute(self, context: Any) -> set[str]:
                if not bpy.data.filepath:
                    self.report({"ERROR"}, "Save the file first")
                    return {"CANCELLED"}
                scene = context.scene
                try:
                    job = submit_render(ctx, bpy.data.filepath, f"{scene.frame_start}-{scene.frame_end}")
                except Exception as e:  # noqa: BLE001
                    self.report({"ERROR"}, str(e))
                    return {"CANCELLED"}
                self.report({"INFO"}, f"Render job {job} submitted")
                return {"FINISHED"}

        for cls, label in (
            (TGZR_OT_example_tasks, "Context tasks"),
            (TGZR_OT_example_mark_done, "Mark done..."),
            (TGZR_OT_example_submit_render, "Submit render"),
        ):
            ctx.register_class(cls)
            ctx.menu(label, cls.bl_idname)


def batch_info(runtime: Any) -> int:
    """A reference entry point (V3-D52): writes what Blender has open to the
    run's result file (``runtime.result_path``) and prints it; returns 0."""
    import json

    import bpy  # pyright: ignore[reportMissingImports]

    info = {
        "entity": runtime.entity.id,
        "lock_hash": runtime.lock_hash,
        "file": bpy.data.filepath,
        "objects": len(bpy.data.objects),
        "blender": bpy.app.version_string,
        "background": bool(bpy.app.background),
        "plugins": [p.name for p in runtime.plugins if p.state == "loaded"],
    }
    if runtime.result_path:
        with open(runtime.result_path, "w", encoding="utf-8") as f:
            json.dump(info, f)
    print("TGZR batch_info:", json.dumps(info), flush=True)
    return 0

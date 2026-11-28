"""The TGZR Deadline event plugin: reports tgzr jobs to their org (headless-and-farm.md).

Installed by ``tgzr-deadline install-plugin <repository>`` with ``tgzr_events.py``
(the logic, standard library only) next to it. Runs in Deadline's Python.
"""

import os
import sys

from Deadline.Events import DeadlineEventListener  # pyright: ignore[reportMissingImports]
from Deadline.Scripting import RepositoryUtils  # pyright: ignore[reportMissingImports]

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tgzr_events import TgzrJobEvents  # noqa: E402  # pyright: ignore[reportMissingImports]


def GetDeadlineEventListener():  # noqa: N802 - Deadline's API
    return TgzrEventListener()


def CleanupDeadlineEventListener(listener):  # noqa: N802
    listener.Cleanup()


class _Job:
    """A Deadline ``Job`` as the logic sees it."""

    def __init__(self, job):
        self._job = job
        self.job_id = job.JobId

    def env(self, key):
        return self._job.GetJobEnvironmentKeyValue(key) or None

    def extra(self, key):
        return self._job.GetJobExtraInfoKeyValue(key) or None

    def set_extra(self, key, value):
        self._job.SetJobExtraInfoKeyValue(key, value)
        RepositoryUtils.SaveJob(self._job)


class TgzrEventListener(DeadlineEventListener):
    def __init__(self):
        super().__init__()
        self.OnJobSubmittedCallback += self.OnJobSubmitted
        self.OnJobStartedCallback += self.OnJobStarted
        self.OnJobFinishedCallback += self.OnJobFinished
        self.OnJobFailedCallback += self.OnJobFailed
        self.OnHouseCleaningCallback += self.OnHouseCleaning
        self.events = TgzrJobEvents(log=self.LogInfo)

    def Cleanup(self):  # noqa: N802
        del self.OnJobSubmittedCallback
        del self.OnJobStartedCallback
        del self.OnJobFinishedCallback
        del self.OnJobFailedCallback
        del self.OnHouseCleaningCallback

    def OnJobSubmitted(self, job):  # noqa: N802
        self.events.on_submitted(_Job(job))

    def OnJobStarted(self, job):  # noqa: N802
        self.events.on_started(_Job(job))

    def OnJobFinished(self, job):  # noqa: N802
        self.events.on_finished(_Job(job))

    def OnJobFailed(self, job):  # noqa: N802
        self.events.on_failed(_Job(job))

    def OnHouseCleaning(self):  # noqa: N802
        for job in RepositoryUtils.GetJobsInState("Active"):
            self.events.on_heartbeat(_Job(job))

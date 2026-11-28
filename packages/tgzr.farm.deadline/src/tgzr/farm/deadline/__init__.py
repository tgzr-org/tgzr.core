"""``tgzr.farm.deadline``: the Deadline adapter for tgzr farm jobs (headless-and-farm.md, V3-D27).

* :mod:`.submit`: :func:`~.submit.submit` sends a submitted ``jobs`` job to
  Deadline (Web Service): a CommandLine job running ``tgzr run --lock <hash>
  --entry ...`` with the job's token, then records Deadline's id.
* :mod:`.events`: the logic of the **TGZR event plugin** (standard library
  only: it runs in Deadline's Python), reporting started, heartbeats,
  completed and failed to the org with the job's token (V3-D33).
* ``tgzr-deadline install-plugin <repository>`` copies the event plugin into
  ``<repository>/custom/events/TGZR``.
"""

from ._version import __version__ as __version__

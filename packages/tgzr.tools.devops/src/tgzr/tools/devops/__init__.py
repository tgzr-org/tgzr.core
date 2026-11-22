"""Developer tools for the tgzr ecosystem.

* :mod:`.skills`: agent skills shipped by Python packages under the
  ``tgzr.agent_skills`` entry-point group: discover, check, sync.
* :mod:`.cli`: the ``tgzr.tools.devops`` command.
"""

from tgzr.tools.devops.skills import (
    ENTRY_POINT_GROUP,
    MANIFEST_NAME,
    SkillConflict,
    SkillError,
    SkillSource,
    SyncReport,
    check_distribution,
    check_skill,
    discover,
    sync,
    synced,
)

__all__ = [
    "ENTRY_POINT_GROUP",
    "MANIFEST_NAME",
    "SkillConflict",
    "SkillError",
    "SkillSource",
    "SyncReport",
    "check_distribution",
    "check_skill",
    "discover",
    "sync",
    "synced",
]

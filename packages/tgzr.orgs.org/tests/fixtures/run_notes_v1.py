"""Subprocess: run notes 1.0.0 against the database given in TGZR_ORG_* env,
migrate, and create N notes. (v1 and v2 cannot share one process: same topics.)"""

import sys

import notes
from tgzr.orgs.org.auth import system_principal
from tgzr.orgs.org.org import Org
from tgzr.orgs.org.settings import OrgSettings

org = Org(OrgSettings(_env_file=None), modules=[notes.module])
org.migrate()
for i in range(int(sys.argv[1])):
    org.commands.execute(system_principal("fixture"), "notes.Note", "create", {"text": f"note {i}"})
org.catch_up()
org.close()
print("ok")

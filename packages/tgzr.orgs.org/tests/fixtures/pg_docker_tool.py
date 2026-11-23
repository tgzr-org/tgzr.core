"""Test helper: run pg_dump/pg_restore inside the compose postgres container
(version-matched with the server), streaming files over stdin/stdout so no
volume mounts or host networking are needed.

    python pg_docker_tool.py pg_dump  --host=.. --port=.. --file=OUT ... DBNAME
    python pg_docker_tool.py pg_restore --host=.. --port=.. ... FILE
"""

import os
import subprocess
import sys
from pathlib import Path

COMPOSE_DIR = Path(__file__).resolve().parents[2]


def main() -> int:
    tool, args = sys.argv[1], sys.argv[2:]
    out_file = None
    in_file = None
    fixed = []
    for a in args:
        if a.startswith("--host="):
            fixed.append("--host=127.0.0.1")
        elif a.startswith("--port="):
            fixed.append("--port=5432")  # inside the container
        elif a.startswith("--file="):
            out_file = a.split("=", 1)[1]
        else:
            fixed.append(a)
    if tool == "pg_restore":
        in_file = fixed.pop()  # last positional arg: the dump file
    cmd = [
        "docker",
        "compose",
        "exec",
        "-T",
        "-e",
        f"PGPASSWORD={os.environ.get('PGPASSWORD', '')}",
        "postgres",
        tool,
        *fixed,
    ]
    stdin = open(in_file, "rb") if in_file else subprocess.DEVNULL
    stdout = open(out_file, "wb") if out_file else None
    try:
        return subprocess.run(cmd, cwd=COMPOSE_DIR, stdin=stdin, stdout=stdout).returncode
    finally:
        if in_file:
            stdin.close()
        if stdout:
            stdout.close()


if __name__ == "__main__":
    sys.exit(main())

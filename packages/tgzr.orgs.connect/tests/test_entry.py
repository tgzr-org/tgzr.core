"""Entry points run by the agent (V3-D52): codes, status, the python-profile runner."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from tgzr.orgs.connect.entry import call_entry, load_entry

HERE = Path(__file__).parent


@pytest.mark.parametrize(
    ("entry", "code"),
    [("cn_entries:ok", 0), ("cn_entries:seven", 7), ("cn_entries:quits", 3), ("cn_entries:Nested.run", 4)],
)
def test_the_exit_code_is_what_the_entry_returns(entry, code, tmp_path):
    status = tmp_path / "status.json"
    assert call_entry(entry, object(), status=status) == code
    assert json.loads(status.read_text())["exit_code"] == code


def test_an_exception_is_code_1_with_its_traceback(tmp_path, capsys):
    assert call_entry("cn_entries:boom", object(), status=tmp_path / "s.json") == 1
    assert "RuntimeError: boom on purpose" in capsys.readouterr().err


def test_bad_entries_are_explained():
    with pytest.raises(ValueError, match="expected 'package.module:function'"):
        load_entry("cn_entries.ok")
    with pytest.raises(TypeError, match="is not callable"):
        load_entry("cn_entries:not_callable")
    assert call_entry("cn_no_such_module:run", object()) == 1


def test_the_python_profile_runner_passes_current_and_the_arguments(tmp_path):
    result, status = tmp_path / "result.json", tmp_path / "status.json"
    env = {
        **os.environ,
        "PYTHONPATH": str(HERE),
        "TGZR_LOCK_HASH": "lock-1",
        "TGZR_RUN_RESULT": str(result),
        "TGZR_RUN_STATUS": str(status),
    }
    argv = [sys.executable, "-m", "tgzr.orgs.connect.entry", "--entry", "cn_entries:writes", "a", "b"]
    proc = subprocess.run(argv, env=env, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(result.read_text()) == {"lock_hash": "lock-1", "argv": ["a", "b"]}
    assert json.loads(status.read_text())["exit_code"] == 0
    usage = subprocess.run([sys.executable, "-m", "tgzr.orgs.connect.entry"], env=env, capture_output=True, text=True)
    assert usage.returncode == 2 and "usage:" in usage.stderr

# Copyright 2026 MachineBoard contributors
# SPDX-License-Identifier: Apache-2.0
"""Offline checks for the installed dashboard and scheduled card-hour report."""
import importlib.util
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("machineboard_report", ROOT / "scripts/report.py")
report = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(report)


def test_demo(tmp_path):
    subprocess.run([sys.executable, "-B", "-X", "utf8", str(ROOT / "scripts/demo.py"), "--check"],
                   cwd=tmp_path, timeout=120, check=True)


def test_schedule_clipping_and_gaps(tmp_path):
    db = tmp_path / "sample.sqlite3"
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE device_spans(host,device,state,start,end)")
        conn.executemany("INSERT INTO device_spans VALUES ('lab',0,?,?,?)",
                         [("占用", 0, 40), ("空闲", 50, 120)])
        conn.commit()
    rows = report.summarize(db, [("lab", 10, 60, 1), ("lab", 40, 100, 1),
                                 ("absent", 10, 100, 1)])
    assert rows == {"lab": (90, 30, 50), "absent": (90, 0, 0)}
    with pytest.raises(ValueError):
        report.summarize(db, [("lab", 10, 20, 1), ("lab", 10, 20, 2)])
    with pytest.raises(sqlite3.OperationalError):
        report.summarize(tmp_path / "missing", [("lab", 0, 1, 1)])
    assert not (tmp_path / "missing").exists()

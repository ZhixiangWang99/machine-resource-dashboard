# Copyright 2026 MachineBoard contributors
# SPDX-License-Identifier: Apache-2.0
"""Read MachineBoard device spans against whole-host reservations, UTC+8."""
import argparse
import csv
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone, timedelta
from pathlib import Path

ZONE = timezone(timedelta(hours=8))


def timestamp(value):
    return datetime.strptime(value.strip(), "%Y-%m-%d %H:%M").replace(tzinfo=ZONE).timestamp()


def summarize(path, reservations):
    groups = defaultdict(list)
    capacity = {}
    for host, a, b, cards in reservations:
        if not host or b <= a or cards <= 0 or capacity.setdefault(host, cards) != cards:
            raise ValueError("检查主机、时间顺序和每台机器固定卡数")
        groups[host].append((a, b))
    if not groups:
        raise ValueError("没有排期")
    rows = {}
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        for host, intervals in groups.items():
            merged = []
            for a, b in sorted(intervals):
                if merged and a <= merged[-1][1]:
                    merged[-1][1] = max(b, merged[-1][1])
                else:
                    merged.append([a, b])
            busy = free = planned = 0
            for a, b in merged:
                planned += (b - a) * capacity[host]
                last = {}
                sql = """SELECT device, state, start, end FROM device_spans
                         WHERE host=? AND start<? AND end>? AND state IN ('占用','空闲')
                         ORDER BY start"""
                for device, state, start, end in db.execute(sql, (host, b, a)):
                    x, y = max(a, start), min(b, end)
                    if x < last.get(device, x) or y <= x:
                        raise ValueError(f"{host} 有重叠或无效采样，请核查数据库")
                    last[device] = y
                    if state == "占用":
                        busy += y - x
                    else:
                        free += y - x
                if len(last) > capacity[host]:
                    raise ValueError(f"{host} 设备数超过排期卡数，仅支持整机排期")
            rows[host] = (planned, busy, free)
    return rows


def show(rows):
    print("主机 | 排期卡时 | 占用卡时 | 空闲卡时 | 未知卡时 | 覆盖率 | 有效占用率 | 排期占用下界")
    for name, (p, b, f) in [*rows.items(), ("合计", tuple(map(sum, zip(*rows.values()))))]:
        valid = b + f
        ratio = f"{b/valid:.1%}" if valid else "N/A"
        print(f"{name} | {p/3600:.3f} | {b/3600:.3f} | {f/3600:.3f} | "
              f"{max(0,p-valid)/3600:.3f} | {valid/p:.1%} | {ratio} | {b/p:.1%}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("schedule", type=Path, help="CSV: host,start,end,cards")
    args = parser.parse_args()
    with args.schedule.open(encoding="utf-8-sig", newline="") as file:
        show(summarize(args.database, [(r["host"].strip(), timestamp(r["start"]),
             timestamp(r["end"]), int(r["cards"])) for r in csv.DictReader(file)]))

# Copyright 2026 MachineBoard contributors
# SPDX-License-Identifier: Apache-2.0
"""Local, temporary, synthetic demo. Never run Monitor.run or contact a host."""
import argparse
import json
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.request import build_opener, ProxyHandler
from unittest.mock import patch

from report import ZONE, summarize, show

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "assets" / "dashboard"))
import board


def simulate(host):
    second = int(board.time.time()) - origin
    first = host["id"] == "demo-1"
    if not first and 1800 <= second < 2100:
        raise ValueError("模拟断采")
    metrics, processes, details = [], [], {}
    for i in range(8):
        busy = (second // 900 + i // 4) % 3 != 0 if first else i < 4
        pid = 2000 + i
        util = 65 + (second // 30 + i) % 30 if busy else 0
        metrics.extend([f"| {i} Ascend-Demo | OK | 180 45 |",
                        f"| 0 | 0000:{i:02x}:00.0 | {util} {41000 if busy else 100} / 65536 |"])
        if not busy:
            processes.append(f"| No running processes found in NPU {i} |")
        else:
            processes.append(f"| {i} 0 | {pid} | python | 41000 |")
            details[str(pid)] = dict(identity_verified=True,
                cwd="/demo/a00000001/vision" if first else "/demo/shared/eval",
                command="python vision.py" if first else "python eval.py")
    output = "\n".join(metrics + ["| NPU Chip | Process id | Process name | Memory |"] + processes)
    cards = board.normalize(dict(kind="NPU", metrics=dict(code=0, out=output),
                                 process_details=details))
    return "demo-boot", cards


def check(server, monitor, now):
    base = "http://127.0.0.1:" + str(server.server_port)
    client = build_opener(ProxyHandler({}))
    def get(path):
        with client.open(base + path, timeout=5) as res:
            return json.load(res) if path != "/" else res.read()
    day = datetime.fromtimestamp(now, ZONE).date()
    assert b"/api/live" in get("/")
    live = get("/api/live")["hosts"]
    assert len(live) == 2 and all(len(h["cards"]) == 8 for h in live)
    assert all(c["kind"] == "NPU" and c["uuid"].startswith("npu-")
               for h in live for c in h["cards"])
    assert [c["state"] for c in live[1]["cards"]] == ["占用"] * 4 + ["空闲"] * 4
    assert get(f"/api/timeline?day={day}")["hosts"]
    assert get("/api/records?unknown=1")["total"] > 0
    assert get("/api/history?days=1")
    assert any(r["status"] == "模拟断采" for r in get("/api/samples?host=demo-2"))
    ranks = get(f"/api/leaderboard?start={origin}&end={now}")
    assert {r["owner"] for r in ranks} >= {"未识别", "a00000001"}
    rows = summarize(monitor.db, [(h["id"], origin, now, 8) for h in live] +
                     [("demo-1", origin+60, now-60, 8)])
    p,b,f = rows["demo-2"]
    assert p == 8*5400 and b == f == 4*(5400-330)
    assert rows["demo-1"][0] == p
    show(rows)
    print("PASS · 首页、六个 API、两种归属、断采与重叠排期")


def main():
    global origin
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8878)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check and not __debug__:
        parser.error("自检需要启用断言，请关闭 Python 优化模式")
    now = int(time.time())
    origin = now - 5400
    with tempfile.TemporaryDirectory() as folder, patch.object(board, "probe", simulate):
        config = Path(folder) / "hosts.json"
        config.write_text(json.dumps([dict(id=f"demo-{i}", name=f"模拟节点 {i}",
            environment="演示数据", address=f"192.0.2.{i}", user="demo") for i in (1,2)]))
        monitor = board.Monitor(config, Path(folder) / "demo.sqlite3")
        monitor.reload()
        for t in range(origin, now+1, 30):
            with patch.object(board, "time", SimpleNamespace(time=lambda: t)):
                for host in monitor.hosts.values():
                    monitor.collect(host)
        with board.ThreadingHTTPServer(("127.0.0.1", 0 if args.check else args.port), board.Handler) as server:
            server.monitor = monitor
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                if args.check:
                    check(server, monitor, now)
                else:
                    print(f"模拟看板 http://127.0.0.1:{server.server_port}/   Ctrl+C 退出", flush=True)
                    while True:
                        time.sleep(30)
                        for host in monitor.hosts.values():
                            monitor.collect(host)
            except KeyboardInterrupt:
                pass
            finally:
                server.shutdown()
                worker.join()


if __name__ == "__main__":
    main()
